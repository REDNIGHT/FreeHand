"""A session driven by a program instead of the terminal interface: the web and desktop interface (server.py).

A Controller owns one session's Agent. It runs each turn in a thread, as the terminal interface does (a snapshot of
the files first, the environment and instructions in front of the first message, messages typed meanwhile delivered at
the model's next step), and reports what happens as plain dicts to whoever listens. What has happened before is read
back from the journal with history(), in the same shapes.
"""
from __future__ import annotations

import base64
import codecs
import hashlib
import json
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Callable, Iterator

from freehand import attachments, conversation_branch, conversation_tree, export, hooks, inputs, questions, session, ui
from freehand import workflow
from freehand.commands import dispatch, wait
from freehand.control_events import OUTPUT_MAX, ControlError, clip, edit_event
from freehand.extensions import history as replay
from freehand.extensions import compaction_settings, context_limits, read_only, reopen_checkout, turn_prompt
from freehand.extensions.context import InteractiveAgent, interactive_context
from freehand.runtime import compaction, imagefiles, osutil
from freehand.runtime.agent import Agent, Cancelled, Resume, SessionBusy, image_part
from freehand.snapshots import SnapshotError, Snapshots
from freehand.suggestions import Suggestions

TAIL_EVERY_S = 0.2            # how often a running command's output file is read for the interface
WATCH_EVERY_S = 0.5           # how often the journal is looked at for what another Freehand process does
IMAGES_MAX = attachments.IMAGES_MAX


# ACP consumes the same replay as the browser.
history = replay.history


def doing(event: dict[str, Any], was: dict[str, Any] | None) -> dict[str, Any] | None:
    """What a turn is at after *event*: thinking, writing, running a command (its first line) or another tool,
    retrying, compacting; None once it ended. Events that say nothing new keep *was*.

    Keep a manual retry visible until the first response event, not just until the request starts."""
    kind = event.get("type")
    if kind == "model_call" and was and was["kind"] == "retrying":
        return was
    if kind in ("model_call", "reasoning", "tool_end", "retry_end"):
        return was if was and was["kind"] == "thinking" else {"kind": "thinking"}
    if kind == "text":
        return was if was and was["kind"] == "writing" else {"kind": "writing"}
    if kind == "tool_start":
        args = event.get("args") if isinstance(event.get("args"), dict) else {}
        description = args.get("description")
        description = " ".join(description.split())[:120] if isinstance(description, str) else ""
        line = description or next((ln.strip() for ln in str(args.get("command") or "").splitlines() if ln.strip()), "")
        label = {"label": description} if description else {}
        return ({"kind": "command", "text": line[:160], **label} if event.get("name") == "bash"
                else {"kind": "tool", "text": str(event.get("name") or ""), **label})
    if kind in ("turn_resume", "retry"):
        return {"kind": "retrying"}
    if kind == "compaction_start":
        return {"kind": "compacting"}
    if kind in ("turn_end", "idle", "interrupt"):
        return None
    return was


def item_summary(item: Any) -> dict[str, Any]:
    """One item of the transcript for the context view: what it is, how big, and how it starts. The three APIs keep
    different shapes; this reads all of them."""
    size = len(json.dumps(item, ensure_ascii=False))
    kind, texts = "note", []
    if isinstance(item, dict):
        role, typ = item.get("role"), item.get("type")
        content = item.get("content")
        blocks = content if isinstance(content, list) else []
        types = {b.get("type") for b in blocks if isinstance(b, dict)}
        if typ == "reasoning" or types & {"thinking", "redacted_thinking"} and not types & {"text", "tool_use"}:
            kind = "reasoning"
        elif typ == "function_call" or role == "assistant" and (item.get("tool_calls") or "tool_use" in types):
            kind = "call"
        elif typ == "function_call_output" or role == "tool" or "tool_result" in types:
            kind = "result"
        elif role == "user":
            kind = "user"
        elif role == "assistant":
            kind = "assistant"
        if isinstance(content, str):
            texts.append(content)
        for b in blocks:
            if isinstance(b, dict):
                texts.append(str(b.get("text") or b.get("content") or (b.get("input") or {}).get("command") or ""))
        texts.append(str(item.get("output") or ""))
        texts += [str(part.get("text") or "") for part in item.get("summary") or [] if isinstance(part, dict)]
        if typ == "function_call":
            try:
                texts.append(str(json.loads(item.get("arguments") or "{}").get("command") or item.get("arguments")))
            except ValueError:
                texts.append(str(item.get("arguments")))
        for call in item.get("tool_calls") or []:
            texts.append(str((call.get("function") or {}).get("arguments") or ""))
    images = json.dumps(item).count('"input_image"') + json.dumps(item).count('"image"') if size < 5_000_000 else 0
    preview = " ".join(" ".join(t for t in texts if t).split())[:160]
    if kind == "user" and preview.startswith("[harness]"):
        kind = "note"
    return {"kind": kind, "chars": size, "preview": preview, "images": images}


said_item = ui.said_item


class _CommandText(str):
    """Keep a command's display data with its exact inbox entry, even for identical expanded strings."""
    display: dict[str, Any]

    def __new__(cls, text: str, display: dict[str, Any]):
        value = super().__new__(cls, text)
        value.display = display
        return value

    def __getnewargs__(self):
        # Some providers copy the request for prompt cache keepalives.
        return str(self), self.display


def _shown(text: str) -> dict[str, Any]:
    return text.display if isinstance(text, _CommandText) else {"text": text}


def _draft_images(files):
    return [{"name": name, "data": base64.b64encode(data).decode("ascii"),
             "url": (image_part(data) or {}).get("image_url")} for name, data in files]


def _steer_images(entry, parts):
    return [{"name": im["name"], "data": part["image_url"].split(",", 1)[1], "url": part["image_url"]}
            for im, part in zip(entry["images"], parts)]


class _WebAgent(InteractiveAgent):
    def load_prompt(self) -> None:
        super().load_prompt()
        if self.cfg.get("read_only"):
            self.prompt += read_only.PROMPT

    def journal(self, kind: str, **fields: Any) -> None:
        # Keep the model transcript and the journal's text intact for rewind and branch matching.
        text = fields.get("text")
        if kind == "user" and isinstance(text, _CommandText):
            fields["display"] = text.display
        super().journal(kind, **fields)


class Controller:
    def __init__(self, session_dir: Path, cwd: Path, *, workbench: Any = None,
                 user_input: bool = False) -> None:
        self.workbench = workbench
        self.dir, self.cwd = session_dir, cwd
        self.history_index = replay.TurnHistoryIndex()
        self.lock = threading.RLock()
        self.agent = _WebAgent(session_dir)
        self.interactive_questions = user_input
        self.question_drafts: dict[str, set[str]] = {}
        self.questions = questions.Questions(self.lock, self.questions_changed, self.send)
        if user_input:
            self.agent.user_input = self.questions
        self.agent.log_to_stderr = False
        self.agent.observer = self.observe
        self.agent.steerable = True                # someone types here: a message can steer a running response
        hooks.attach(self.agent, session_dir, cwd)
        resumed = bool(self.agent.start())
        context_limits.fill_missing_window(self.agent.cfg, session.context_window)
        self.workflow_stage = (workflow.load_task(self.dir) or {}).get("stage")
        self.flow_handoff: dict | None = None
        self.flow_auto_commit = False
        session.apply_conversation_settings(self.agent)
        self.fresh = not resumed or not self.agent.items
        self.snaps = Snapshots(session_dir, Path(self.agent.cfg.get("workdir") or cwd))
        self.listeners: list[Callable[[dict[str, Any]], Any]] = []
        # A restore may wait on a snapshot whose completion needs self.lock.
        self.folder_lock = threading.Lock()
        self.dispatches: dict[str, Any] = {}
        self.checkout_turn: object | None = None
        self.pending_checkout = None
        self._busy = False
        self.stopping = False
        self._interrupted_event: dict[str, Any] | None = None
        self.last_turn: dict[str, Any] | None = None
        self.worker: threading.Thread | None = None
        self.waiting: list[dict[str, Any]] = []
        self.wait_message: wait.Message | None = None
        self._chat_effort: str | None = None  # while a queued turn uses its own level
        self.deferred: list[tuple[str, list[tuple[str, bytes]]]] = []
        self.shell_proc: list[Any] | None = None       # the `!command` running, for Esc to stop
        self.shell_cancel: threading.Event | None = None
        self.pending_session_only: set[str] = set()
        self.pending: dict[str, Any] = {}       # settings chosen mid-turn take effect once it is over
        self.tail: threading.Event | None = None          # set to stop reading the running command's output
        # Several file-revert notices can be visible at once. Never use the forced rewind's recovery slot.
        self._file_reverts: dict[str, tuple[str, list[str]]] = {}
        self._last_snap: threading.Event | None = None    # latest background snapshot, awaited by undo/rewind/branch
        self.retry: dict[str, Any] | None = None
        self.doing: dict[str, Any] | None = None          # what a working turn is at now, for Activity to show
        self.transport_notice: dict[str, Any] | None = None
        self.seq = 0
        self.buffer: deque[dict[str, Any]] = deque(maxlen=500)   # recent events for SSE Last-Event-ID replay
        # A tab can leave before a follow-up is returned. Keep it until the draft save succeeds.
        self.pending_returns: dict[str, dict[str, Any]] = {}
        self.titling = False
        self.asked_at = 0.0                               # when the person last sent a message that started a turn
        self._said, self._said_at = "", -1                # the reply being streamed, and the items before it
        self._said_turn: int | None = None
        self._reply_start = 0                             # journal offset before the current call
        # Another Freehand process (the terminal, a second server) may run a turn of this session: it holds the
        # session's lock, and what it does goes into the journal. A watcher follows it for the page.
        self.elsewhere = self.locked_elsewhere()
        self.elsewhere_since: float | None = None
        self.journal_size = self._journal_size()          # how much of the journal this process has accounted for
        self._closed = threading.Event()
        self.mcp_names: list[str] | None = None
        self.mcp_refresh: str | None = None
        self.suggestions = Suggestions(self.dir / ".state" / "suggestion.json", self.publish_suggestion)
        try:
            marker = json.loads(osutil.read_text((self.dir / ".state" / "workbench.json")))
        except (OSError, ValueError):
            marker = {}
        self.suggestion_turn = (marker.get("turn_id") if isinstance(marker, dict)
                                and marker.get("outcome") in ("replied", "done") else None)
        conversation_branch.initialize(self.dir, self.cwd)
        workflow.sync_read_only(self)  # A deferred move may have outlived the previous service.
        threading.Thread(target=self.watch, name="freehand-watch", daemon=True).start()

    # ---- what listeners get --------------------------------------------------------------------------------------- #
    def emit(self, event: dict[str, Any]) -> None:
        if event.get("type") == "turn_end":
            self.suggestion_turn = uuid.uuid4().hex if event.get("status") in ("replied", "done") else None
            try:
                session._atomic_write_json(self.dir / ".state" / "workbench.json",
                                           {"outcome": event.get("status"), "time": time.time(),
                                            "turn_id": self.suggestion_turn,
                                            "summary": str(event.get("summary") or "")[:300]})
            except OSError:
                pass  # An optional inbox marker must not make an otherwise completed turn fail.
        with self.lock:
            kind = event.get("type")
            if kind in ("questions_changed", "queue_changed", "unqueued", "external", "stopping", "idle"):
                dispatch.activity_changed(self)
            if kind == "retry":
                self.retry = dict(event)
            elif kind in ("model_call", "text", "reasoning", "tool_start", "retry_end", "turn_end",
                          "transport_fallback"):
                self.retry = None
            self.doing = doing(event, self.doing)
            if kind == "transport_fallback":
                self.transport_notice = dict(event)
            elif kind in ("model_call", "turn_end"):
                self.transport_notice = None
            if kind == "text":                        # with its number, for a page that opens between two of them
                self._said += event["delta"]
            elif kind == "turn_end":
                self._said = ""
                self.last_turn = {"status": event.get("status"), "summary": str(event.get("summary") or "")[:300]}
            self.seq += 1
            event = {**event, "seq": self.seq}
            if kind == "returned":
                event["return_id"] = uuid.uuid4().hex
                self.pending_returns[event["return_id"]] = event
            elif kind == "turn_end" and event.get("status") == "interrupted" and event.get("give_back"):
                # Keep stopped follow-ups until a tab saves them, so switching chats mid-Stop cannot lose them.
                return_id = uuid.uuid4().hex
                event["return_id"] = return_id
                self.pending_returns[return_id] = {
                    "type": "returned",
                    "texts": list(event["give_back"]),
                    "images": list(event.get("returned_images") or []),
                    "return_id": return_id,
                    "seq": self.seq,
                }
            self.buffer.append(event)
            listeners = list(self.listeners)
        for listener in listeners:
            try:
                listener(event)
            except Exception:  # noqa: BLE001  (an interface that went away must not stop the turn)
                pass

    def _reply_written(self, start: int, size: int) -> bool:
        # The agent appends to items before writing the assistant record. Only the latter is visible to history.
        if size <= start:
            return False
        with (self.dir / "log" / "journal.jsonl").open("rb") as stream:
            stream.seek(start)
            while stream.tell() < size:
                line = stream.readline(size - stream.tell())
                if not line:
                    break
                try:
                    if json.loads(line).get("kind") == "assistant":
                        return True
                except ValueError:
                    continue  # a partial record is not visible to history either
        return False

    def opening_history(self, mode: str) -> dict[str, Any] | None:
        # A reply can move from the live buffer to the journal while a page is being read. Retry that handoff,
        # not every text delta, and never hold the stream lock during disk I/O.
        for _ in range(3):
            size = self._journal_size()
            if mode == "page":
                page = replay.history_page(self.dir)
            elif mode == "recent":
                page = self.history_index.page(self.dir)
            else:
                page = {"history": history(self.dir)}
            if page is None:
                return None
            with self.lock:
                said, start, seq = self._said, self._reply_start, self.seq
                turn = self._said_turn
                returned = list(self.pending_returns.values())
                # A child can open after send() emitted the question but before the worker journaled it.
                # The stream starts after seq, so include that live echo with the opening page.
                if mode == "page" and self.busy:
                    for event in reversed(self.buffer):
                        if event["type"] in ("idle", "model_call", "turn_end"):
                            break
                        if event["type"] == "user" and event.get("n") == page["total"]:
                            page["pending_user"] = event
                            break
            if said and self._reply_written(start, size):
                said = ""
            if size == self._journal_size():
                return {**page, "said": said, "said_turn": turn, "seq": seq, "returned": returned}
        return None

    def replay_after(self, last_seq: int) -> list[dict[str, Any]] | None:
        """Events emitted after *last_seq* when still in the ring buffer, or None if the gap is too old."""
        with self.lock:
            if last_seq < 0 or last_seq > self.seq:
                return None
            if last_seq == self.seq:
                return []
            if not self.buffer or self.buffer[0]["seq"] > last_seq + 1:
                return None
            return [ev for ev in self.buffer if ev["seq"] > last_seq]

    @property
    def busy(self) -> bool:
        return self._busy

    @busy.setter
    def busy(self, value: bool) -> None:
        self._busy = value
        dispatch.activity_changed(self)

    def dispatch_state(self) -> list[dict]:
        return [run.panel(key) for key, run in self.dispatches.items()]

    def dispatch_changed(self) -> None:
        self.emit({"type": "dispatch_changed", "dispatches": self.dispatch_state()})

    def opening_state(self) -> dict[str, Any]:
        state = self.state()
        state['checkoutPreview'] = conversation_branch.preview(self.dir, Path(state['cwd']))
        return state

    def state(self, *, sync_workflow: bool = True) -> dict[str, Any]:
        """What an interface shows around the conversation: the model, the context, the cost."""
        cfg, m = self.agent.cfg, self.agent.meta
        opts = compaction.settings(cfg)
        limit = compaction.threshold(cfg, opts if opts["enabled"] else {**opts, "threshold_tokens": None})
        with self.lock:
            info = session.info(self.dir)
            if sync_workflow:
                workflow.sync_archive(self, info)
            dispatches = self.dispatch_state()
            # The formatted text already contains the file contents. Only withdrawal needs the recovery copy.
            waiting = []
            for entry in self.waiting:
                shown = {**entry, **_shown(entry["text"])}
                shown.pop("draft_files", None)
                waiting.append(shown)
            if self.wait_message:
                waiting.append(self.wait_message.entry)
            queued = [e["text"] for e in waiting]
            effort = self._chat_effort or cfg.get("reasoning_effort")
            resuming = bool(self.doing and self.doing["kind"] == "retrying")
        return {"id": self.dir.name, "title": info.get("title") or "", "cwd": str(self.cwd), "busy": self.busy,
                **({"quoted_title": True} if info.get("quoted_title") else {}),
                "project": session.project_path(info), "stopping": self.stopping,
                "retry": self.retry, "transport_notice": self.transport_notice,
                "resuming": resuming,
                "elsewhere": bool(self.elsewhere and not self.busy),
                "pinned": bool(info.get("pinned")), "archived": bool(info.get("archived")),
                "image_max_bytes": attachments.budget(cfg), "images_dir": str(self.dir / "images"),
                "workdir": str(cfg.get("workdir") or self.cwd),
                "read_only": cfg.get("read_only") is True,
                "input_locked": cfg.get("input_locked") is True,
                "workflow_stage": self.workflow_stage,
                "workflow_pinned": bool(info.get("flow_pinned_at")),
                "workflow_locked": workflow.input_locked(self),
                "model": cfg.get("model"), "reasoning_effort": effort,
                "turn_effort": cfg.get("reasoning_effort"),     # a queued message's own level while it runs
                "efforts": session.model_efforts(cfg, self.pending.get("model") or cfg.get("model")),
                "compaction": dict(cfg.get("compaction") or {}), "compaction_status": {**opts, "limit": limit},
                "progress_updates": cfg.get("progress_updates") is True,
                "request_user_input": cfg.get("request_user_input", True) is True,
                "next_question": cfg.get("next_question") is True, "suggestion_turn": self.suggestion_turn,
                "provider": cfg.get("provider") or "openai-responses", "models_scope": ui.models_scope(cfg),
                # which saved connection it runs on: the picker keeps recent and favorite models per connection
                "connection": cfg.get("connection_id") or "current",
                "account": self.account(), "service": ui.service_text(cfg, str(m.get("auth") or "")),
                "context_tokens": m.get("last_context_tokens") or 0, "context_window": cfg.get("context_window"),
                "context_share": ui.context_share(self.agent), "cost": ui.cost_text(self.agent, long=False),
                "model_calls": m.get("model_calls", 0),
                "since": self.asked_at if self.busy else self.elsewhere_since if self.elsewhere else None,
                "steer": bool(hasattr(self.agent.provider, "steerable") and self.agent.provider.steerable(self.agent)),
                "commands": m.get("bash_calls", 0), "items": len(self.agent.items),
                "undo_off": self.snaps.disabled, "queued": queued,
                "questions": self.questions.snapshot(), "dispatches": dispatches,
                "queued_messages": waiting, "pending": dict(self.pending)}

    def park_question_drafts(self, window: str, ids: list[str]) -> None:
        # An unmounted form cannot answer the end-of-turn check. Only the IDs leave the window.
        with self.lock:
            for key in self.questions.pending:
                if key in ids:
                    self.question_drafts.setdefault(key, set()).add(window)
                    self.questions.draft(key, True)
                elif window in self.question_drafts.get(key, ()):
                    self.question_drafts[key].remove(window)
                    self.questions.draft(key, bool(self.question_drafts[key]))

    def questions_changed(self) -> None:
        for key in self.question_drafts.keys() - self.questions.pending.keys():
            del self.question_drafts[key]
        if self.dispatches:
            blocked = any(q["wait"] for q in self.questions.snapshot())
            for run in self.dispatches.values():
                run.sync_wait(blocked)
        self.emit({"type": "questions_changed", "state": self.state()})

    def answer(self, key: str, answers: list[str] | None) -> None:
        with self.lock:
            if self.stopping:
                raise ControlError("This turn is stopping.")
            try:
                self.questions.answer(key, answers)
            except ValueError as exc:
                raise ControlError(str(exc)) from None

    def invalidate_suggestion(self, *, persist: bool = True) -> None:
        self.suggestions.cancel()
        self.suggestion_turn = None
        if not persist:
            return
        path = self.dir / ".state" / "workbench.json"
        try:
            marker = json.loads(osutil.read_text(path))
            if not isinstance(marker, dict):
                return
            marker.pop("turn_id", None)
            session._atomic_write_json(path, marker)
        except (OSError, ValueError):
            pass

    def refresh_conversation_settings(self) -> None:
        with self.lock:
            if self.closed or self.busy:
                return
            was_enabled = self.agent.cfg.get("next_question") is True
            if session.apply_conversation_settings(self.agent):
                if was_enabled and not self.agent.cfg.get("next_question"):
                    self.suggestions.cancel()
                if self.listeners:
                    self.emit({"type": "flags", "state": self.state()})

    def suggest(self, turn: str, *, cancel: bool = False) -> dict[str, Any]:
        with self.lock:
            if not turn or turn != self.suggestion_turn:
                return {"turn": turn, "status": "stale", "text": ""}
            if cancel:
                self.suggestions.cancel(turn)
                return {"turn": turn, "status": "cancelled", "text": ""}
            # Another local service may have disabled suggestions since this tab opened.
            self.refresh_conversation_settings()
            if self.closed or self.busy or self.elsewhere or self.agent.cfg.get("next_question") is not True:
                return {"turn": turn, "status": "disabled", "text": ""}
            return self.suggestions.request(turn, self.agent.cfg, replay.history_index(self.dir).recent_text(self.dir))

    def publish_suggestion(self, result: dict[str, Any]) -> None:
        with self.lock:
            if (not self.closed and not self.busy and result["turn"] == self.suggestion_turn
                    and self.agent.cfg.get("next_question") is True):
                self.emit({"type": "suggestion", **result})

    def account(self) -> str:
        """How this session signs its requests, in the page's words: the terminal's commands are not where a person
        in the browser signs in, and a service of its own address that needs no key is not "not signed in"."""
        text = ui.plan_text(self.agent)
        if session.credentials_problem(self.agent.cfg) is None and (text.startswith("Not signed in")
                                                                     or text.endswith(("no API key", ui.NAME_A_KEY))):
            return f"Using {self.agent.cfg.get('api_base') or 'the configured service'}"
        return (text.replace("/login, or set", "sign in under Settings, or set")
                .replace("no key: freehand login anthropic", "no key: add one under Settings"))

    # ---- another process at work on this session ------------------------------------------------------------------ #
    def _journal_size(self) -> int:
        try:
            return (self.dir / "log" / "journal.jsonl").stat().st_size
        except OSError:
            return 0

    @contextmanager
    def session_lock(self, *, busy_error: Exception | None = None) -> Iterator[None]:
        """Take only the cross-process session lock. Callers retain their own in-process lock order."""
        try:
            with self.agent._session_lock():
                yield
        except SessionBusy:
            if busy_error is not None:
                raise busy_error from None
            raise ControlError("This conversation is running in another Freehand process.") from None

    def locked_elsewhere(self) -> bool:
        """Whether another Freehand process runs a turn of this session now: it holds the session's lock. Looked at
        with a shared lock let go at once, and only when there is reason to (see watch), since the other process
        could not take the lock in the moment this one holds it."""
        if not osutil.can_lock() or self.busy:
            return False
        try:
            fd = os.open(session.session_lock_path(self.dir), os.O_RDONLY)
        except OSError:
            return False
        try:
            osutil.lock(fd, exclusive=False, blocking=False)
        except OSError:
            return True
        else:
            osutil.unlock(fd)
            return False
        finally:
            os.close(fd)

    def mine(self) -> None:
        """What this process wrote to the journal is not another's work."""
        self.journal_size = self._journal_size()

    @property
    def closed(self) -> bool:
        return self._closed.is_set()

    @closed.setter
    def closed(self, value: bool) -> None:
        if value:
            self._closed.set()  # wake the watcher now, even when many histories are opened in one polling interval
        else:
            self._closed.clear()

    def can_evict(self) -> bool:
        """Under the controller lock: don't lose state that cannot be rebuilt from disk."""
        return not (self.busy or self.elsewhere or self.listeners or self.pending_returns or self._file_reverts
                    or self.wait_message or self.waiting or self.deferred
                    or self.snaps.overwritten or self.folder_lock.locked() or self.workflow_stage == "running"
                    or self.questions.pending or (self._last_snap and not self._last_snap.is_set())
                    or self.suggestions.saved.get("status") == "pending")

    def watch(self) -> None:
        """Follow another process's turn: when the journal grows while nothing runs here, the page gets the session
        again as it now is ("external"), with whether that turn still runs; once it ends, this agent takes up its
        transcript, so the next message here goes on from it."""
        while not self._closed.wait(WATCH_EVERY_S):
            if self.busy:
                continue
            size = self._journal_size()
            if size == self.journal_size and not self.elsewhere:
                continue
            with self.lock:
                if self.busy or self.closed:
                    continue
                # A local writer (notably record_merge) can call mine() between the poll and this lock.
                # Recheck both the journal and the external writer before announcing a new page.
                size = self._journal_size()
                was = self.elsewhere
                if size == self.journal_size and not was:
                    continue
                now = self.locked_elsewhere()
                if size == self.journal_size and now == was:
                    continue
                try:
                    page = replay.history_page(self.dir)
                    shown = page["history"]
                except (OSError, ValueError):      # a line half written as it was read: looked at again next time
                    continue
                self.invalidate_suggestion(persist=False)
                self.journal_size = size
                self.elsewhere = now
                self.last_turn = None                      # another process ran a turn: ours is no longer the last
                if not now:
                    self.agent.sync()
                    self.fresh = self.fresh and not self.agent.items
                asks = [e for e in shown if e["type"] == "user" and not e.get("queued")]
                self.elsewhere_since = ((asks[-1].get("at") if asks else None) or time.time()) if now else None
                self.emit({"type": "external", "state": self.state(), **page, "done": was and not now})
                task = self._idle_task() if not now else None
            if task:
                self.workbench.hub.workflow.on_idle(self, task)

    def observe(self, kind: str, data: dict[str, Any]) -> None:
        if kind == "model_call":
            start = self._journal_size()
            with self.lock:
                self._said, self._said_at = "", len(self.agent.items)
                self._said_turn = data.get("turn")
                self._reply_start = start
            self.emit({"type": "model_call", "turn": data.get("turn")})
        elif kind == "stream":
            current = self.doing
            if self.retry or (current and current["kind"] == "retrying"):
                self.emit({"type": "retry_end"})
            event, d = data["event"], data["data"]
            if event == "response.output_text.delta":
                self.emit({"type": "text", "delta": d.get("delta", "")})
            elif event == "response.reasoning_summary_text.delta":
                self.emit({"type": "reasoning", "delta": d.get("delta", "")})
            elif event in ("response.output_item.done", "response.completed", "response.reasoning_summary_part.done"):
                self.emit({"type": "block_end"})
        elif kind == "tool_start":
            self.emit({"type": "tool_start", "name": data["name"], "args": data["args"]})
            if data["name"] == "bash" and data.get("output"):
                self.follow_output()
        elif kind == "tool_end":
            if self.tail:
                self.tail.set()
            output, ok, status = str(data["result"]), True, ""
            event: dict[str, Any] = {"type": "tool_end", "name": data["name"]}
            if data["name"] == "bash":
                # An interrupted watch may not have made its final poll.
                if self.dispatches:
                    with self.lock:
                        for run in self.dispatches.values():
                            if run.watching and run.sync_wait(False):
                                self.dispatch_changed()
                output, ok, status = ui.bash_parts(output)
            elif data["name"] == "request_user_input":
                event["answers"] = questions.answered(output)
                event["request"] = questions.pending_id(output)
                status, output = questions.receipt(output)
                ok = bool(status)
            self.emit({**event, "output": clip(output), "ok": ok, "status": status})
        elif kind in ("compaction_start", "turn_resume"):
            self.emit({"type": kind})
        elif kind in ("compaction", "compaction_failed"):
            self.emit({"type": "compaction", "note": ui.compaction_note(data), "state": self.state()})
        elif kind == "transcript_edit":
            self.emit({**edit_event(data, data.get("when") == "between turns"), "state": self.state()})
        elif kind == "delivered":
            text = data.get("text", "")
            with self.lock:
                entry = self.forget_waiting(text, "steer")
                pictures = replay.store_turn_images(self.dir, [base64.b64decode(p["image_url"].split(",", 1)[1])
                                                               for p in data.get("images", [])])
            self.emit({"type": "user", **_shown(text), "queued": True,
                       "queue_id": entry.get("id") if entry else None, "images": len(pictures), "pictures": pictures})
        elif kind == "retry":
            self._said = ""                               # the call streams the whole reply again
            self.emit({"type": "retry", **data})
        elif kind == "transport_fallback":
            self._said = ""
            self.emit({"type": kind, **data})

    def follow_output(self) -> None:
        """While a command runs, pass on what it prints. The runtime writes a command's output to a file of its own
        as it comes; that file is read here, so the runtime does not have to know anybody is watching."""
        out_dir = self.agent.out_dir
        try:
            before = set(os.listdir(out_dir))
        except OSError:
            return
        stop = self.tail = threading.Event()

        def read() -> None:
            path, sent, skipped = None, 0, False
            decoder = codecs.getincrementaldecoder("utf-8")("replace")
            while sent < OUTPUT_MAX:
                done = stop.wait(TAIL_EVERY_S)
                if path is None:
                    try:
                        new = sorted(set(os.listdir(out_dir)) - before)
                    except OSError:
                        new = []
                    path = out_dir / new[-1] if new else None
                if path is not None:
                    try:
                        with open(path, "rb") as f:
                            f.seek(decoder_pos[0])
                            raw = f.read(OUTPUT_MAX * 4)
                    except OSError:
                        raw = b""
                    decoder_pos[0] += len(raw)
                    text = decoder.decode(raw)
                    if not skipped and "\n" in text:       # the file's first line is the command itself
                        text, skipped = text.split("\n", 1)[1], True
                    elif not skipped:
                        text = ""
                    if text and not done:
                        sent += len(text)
                        self.emit({"type": "tool_output", "delta": text})
                if done:
                    return

        decoder_pos = [0]
        threading.Thread(target=read, name="freehand-tail", daemon=True).start()

    # ---- turns ---------------------------------------------------------------------------------------------------- #
    def queue_images(self, images):
        return [{"name": name, "picture": export.store_image(self.dir / ".state" / "queue", data).name}
                for name, data in images or []]

    def _check_input_mode(self) -> None:
        workflow.sync_archive(self)
        if self.agent.cfg.get("input_locked"):
            if self.workflow_stage:
                raise ControlError("已归档，取消归档后可发送消息。")
            raise ControlError("当前对话已禁止发送，请先切换对话模式。")

    def check_input(self) -> None:
        self._check_input_mode()
        if workflow.input_locked(self):
            raise ControlError("Pause the flow before sending. 请先暂停本流再发送消息。")

    def send(self, text: str | Resume, images: list[tuple[str, bytes]] | None = None, mode: str = "steer",
             *, display: dict[str, Any] | None = None, queue_id: str = "", unattended: bool = False,
             flow_handoff: dict | None = None, flow_auto_commit: bool = False, draft_files: list | None = None) -> str:
        """Start a turn, steer the running one, or defer a separate turn until it finishes.
        Returns "started" or "queued". Raises ControlError when there is nothing to sign a request with."""
        if mode not in ("steer", "queue"):
            raise ControlError("Message mode must be steer or queue.")
        if isinstance(text, str):
            text = text.strip()
            if not text and not images:
                raise ControlError("The message is empty.")
            text = text or "(see the image)"
            if display:
                text = _CommandText(text, display)
        with self.lock:
            self._check_open()
            # Only the scheduler starts the execution it just locked. Late answers and merge handoffs are new turns.
            if self.workflow_stage == "running" and flow_handoff is not None:
                self._check_input_mode()
            else:
                self.check_input()
            # A flow owns the queue: a follow-up must not start under the previous stage's mode.
            if self.workflow_stage or isinstance(text, Resume):
                self.idle()
            conversation_branch.check_send(self)
            self.snaps.check_indexes()
            if isinstance(text, Resume):
                self.agent.sync()
                if not self.agent.can_resume(text.turn):
                    raise ControlError("This failed request is no longer current.")
            elif self.busy:
                parts = [image_part(data) for _, data in images or []]
                attachments = self.queue_images(images)
                entry = {"id": uuid.uuid4().hex, "text": text, "mode": mode, "images": attachments}
                if draft_files:
                    entry["draft_files"] = draft_files
                self.waiting.append(entry)
                if mode == "queue":
                    cfg = self.agent.cfg
                    entry["model"] = self.pending.get("model") or cfg.get("model")
                    entry["connection"] = self.pending.get("connection") or cfg.get("connection_id") or "current"
                    offered = session.model_efforts(cfg, entry["model"])
                    if offered:
                        entry["efforts"] = offered
                        effort = self.pending.get("reasoning_effort") or self._chat_effort or cfg["reasoning_effort"]
                        entry["reasoning_effort"] = session.fit_effort(effort, offered)
                    self.deferred.append((text, list(images or [])))
                else:
                    self.agent.queue_message(text, [p for p in parts if p])
                self.emit({"type": "queue_changed", "state": self.state()})
                return "queued"
            if self.locked_elsewhere():
                self.elsewhere = True
                raise ControlError("The model is working on this session in another Freehand window or terminal. "
                                   "Your message stays in the input: send it once that turn is done.")
            if osutil.WINDOWS and not osutil.find_bash():
                raise ControlError(f"Freehand needs Git Bash: {osutil.NO_BASH}. Then restart Freehand and send again.")
            problem = session.credentials_problem(self.agent.cfg)
            if problem:
                raise ControlError(problem)
            # A failed journal read must leave this controller idle and the workflow queue untouched.
            if isinstance(text, str):
                number = self.asked_count()
            workflow.sync_read_only(self)
            if self.workflow_stage == "queued":
                workflow.queue_reply(self, pending=True)
            self.invalidate_suggestion()
            self._set_interactive(not unattended)
            self.agent.reset_cancel()
            self.stopping = False
            self.flow_handoff = flow_handoff
            self.flow_auto_commit = flow_auto_commit
            self.last_turn = None  # A pause may arrive before the new worker starts.
            self.busy = True
            self.asked_at = time.time()
        if isinstance(text, str):
            event = {"type": "user", **_shown(text), "images": len(images or []), "n": number}
            if queue_id:
                event["queue_id"] = queue_id
                event["pics"] = [p["image_url"] for _, data in images or [] if (p := image_part(data))]
            self.emit(event)
        self.worker = threading.Thread(target=self.work, args=(text, images or []), name="freehand-turn", daemon=True)
        self.worker.start()
        return "started"

    def _set_interactive(self, interactive: bool) -> None:
        handler = self.questions if self.interactive_questions and interactive else None
        if self.agent.user_input is not handler:
            self.agent.user_input = handler
            self.agent.load_prompt()

    def forget_waiting(self, text: str, mode: str) -> dict[str, Any] | None:
        """Delivery must not consume an identical message queued in the other mode."""
        for i, entry in enumerate(self.waiting):
            if entry["text"] == text and entry["mode"] == mode:
                return self.waiting.pop(i)
        return None

    def set_queue_effort(self, queue_id: str, effort: str) -> None:
        with self.lock:
            for i, entry in enumerate(self.waiting):
                if entry["id"] != queue_id or entry["mode"] != "queue":
                    continue
                if effort not in session.model_efforts(self.agent.cfg, entry.get("model")):
                    raise ControlError("Choose a reasoning effort supported by this model.")
                # Earlier queue snapshots may still be in the event replay buffer.
                self.waiting[i] = {**entry, "reasoning_effort": effort}
                self.emit({"type": "queue_changed", "state": self.state()})
                return
            raise ControlError("This message is no longer waiting for a separate turn.")

    def unqueue(self, text: str, queue_id: str = "") -> dict[str, Any]:
        """An ID identifies a particular follow-up even when several have identical text."""
        with self.lock:
            if self.wait_message and self.wait_message.entry["id"] == queue_id:
                wait_message, self.wait_message = self.wait_message, None
                return self._withdrawn(wait_message.entry, _draft_images(wait_message.images))
            deferred = [e for e in self.waiting if e["mode"] == "queue"]
            if queue_id:
                entry = next((e for e in self.waiting if e["id"] == queue_id), None)
            else:
                # Text-only withdrawal takes the newest deferred match before trying the inbox.
                entry = next((e for e in reversed(deferred) if e["text"] == text), None)
                if entry is None:
                    entry = next((e for e in reversed(self.waiting) if e["text"] == text), None)
            if entry is None:
                raise ControlError("The model has read it already.")
            text = entry["text"]
            if entry["mode"] == "queue":
                _, files = self.deferred.pop(deferred.index(entry))
                images = _draft_images(files)
            else:
                latest = next(e for e in reversed(self.waiting) if e["mode"] == "steer" and e["text"] == text)
                if latest is not entry:
                    raise ControlError("Take back the newest matching message first.")
                parts = self.agent.withdraw_pending(text)
                if parts is None:
                    raise ControlError("The model has read it already.")
                images = _steer_images(entry, parts)
            self.waiting.remove(entry)
            return self._withdrawn(entry, images)

    def _withdrawn(self, entry, images) -> dict[str, Any]:
        # Keep a recoverable copy before announcing removal. An answer goes back to its question instead.
        text, key = entry["text"], entry["id"]
        returned = None
        if not self.questions.reopen(text):
            returned = {"type": "returned", "return_id": key, "texts": [_shown(text)["text"]], "images": images}
            if entry.get("draft_files"):
                returned["files"] = entry["draft_files"]
            self.pending_returns[key] = returned
        state = self.state()
        self.emit({"type": "unqueued", **_shown(text), "queue_id": key, "state": state})
        return {"state": state, "returned": returned}

    def name(self) -> None:
        """The session's name, from its first exchange, when the person has not given it one."""
        title = session.auto_title(self.dir)
        if title:
            self.emit({"type": "title", "title": title})

    def asked(self) -> list[dict[str, Any]]:
        """The messages the person sent as turns (not the ones delivered mid-turn), oldest first."""
        return [e for e in export.timeline(self.dir) if e["kind"] == "user" and not e.get("queued")]

    def asked_count(self) -> int:
        """How many messages the person sent as turns, without rebuilding the timeline."""
        return len(replay.history_index(self.dir).turns)

    def work(self, text: str | Resume, images: list[tuple[str, bytes]]) -> None:
        branch_problem = None
        completed = False
        finished = False
        task = None
        try:
            message: str | Resume | None = text
            effort = None
            while message:
                with self.lock:
                    self.last_turn = None
                    self.checkout_turn = object()
                if not self._turn_with_effort(message, images, effort):
                    break
                with self.lock:
                    self.checkout_turn = None
                    if self.dispatches:
                        self.dispatches.clear()
                        self.dispatch_changed()
                    if self.stopping:
                        break                        # Stop came while the finished turn's file changes were compared
                    # Leave follow-ups in their original slots until the chosen route is ready. On failure the
                    # normal checkout cleanup cancels any pending move and returns the unsent text and images.
                    if self.waiting or self.deferred:
                        try:
                            self.snaps.check_indexes()
                        except session.SettingsError as exc:
                            branch_problem = str(exc)
                            break
                    own = self._next_model()
                    changed = bool(self.pending or own)
                    if changed:
                        problem = self._borrow_model(*own) if own else self.apply_pending()
                        if problem:
                            branch_problem = problem
                            break
                    leftovers = self.agent.take_pending(limit=1)
                    message, parts = leftovers[0] if leftovers else (None, [])
                    mode = "steer"
                    images = [("image", base64.b64decode(p["image_url"].split(",", 1)[1])) for p in parts]
                    if message is None and self.deferred:
                        message, images = self.deferred.pop(0)
                        mode = "queue"
                        parts = [image_part(data) for _, data in images]
                        parts = [p for p in parts if p]
                    if message:
                        # An earlier turn may have changed branches since this follow-up was queued.
                        try:
                            conversation_branch.check_send(self)
                        except ControlError as exc:
                            if mode == "queue":
                                self.deferred.insert(0, (message, images))
                            else:
                                # Already taken from the inbox, but still owed to its original composer slot.
                                for entry in self.waiting:
                                    if entry["mode"] == mode and entry["text"] == message:
                                        entry["blocked"] = parts
                                        break
                            branch_problem = str(exc)
                            break
                        # A manually queued follow-up does not inherit an automatic task's unattended mode.
                        self._set_interactive(True)
                        entry = self.forget_waiting(message, mode)
                        effort = entry.get("reasoning_effort") if entry else None
                        if changed:
                            self.emit({"type": "queue_changed", "state": self.state()})
                        self.emit({"type": "user", **_shown(message), "images": len(images),
                                   "queue_id": entry.get("id") if entry else None,
                                   "pics": [p["image_url"] for p in parts], "n": self.asked_count()})
                    else:
                        if not self.pending_checkout:
                            # The last queue drain and idle transition must be atomic with an asynchronous answer.
                            finished = True
                            task = self._finish_work(branch_problem, completed=True)
                            return
                        completed = True
                        break
                    # A queued follow-up was written against the old checkout. Never carry the switch to its end.
                    if self.pending_checkout:
                        branch_problem = self.pending_checkout.finish(self, False)
                        self.pending_checkout = None
        finally:
            if not finished:
                task = self._finish_checkout(completed, branch_problem)
            # Advancing a flow can take other controller locks. Release this one first.
            if task:
                self.workbench.hub.workflow.on_idle(self, task)

    def _next_model(self) -> tuple[str, str] | None:
        """The model and connection of the queued message up next, when the chat's latest choice is another."""
        if not self.deferred or any(e["mode"] == "steer" for e in self.waiting):
            return None
        entry = next((e for e in self.waiting if e["mode"] == "queue"), None)
        if not entry or not entry.get("model"):
            return None
        cfg = self.agent.cfg
        chosen = (self.pending.get("model") or cfg.get("model"),
                  self.pending.get("connection") or cfg.get("connection_id") or "current")
        own = (entry["model"], entry["connection"])
        return own if own != chosen else None

    def _borrow_model(self, model: str, connection: str) -> str | None:
        """Run the next queued message on its own model. The chat's choice stays pending until the queue is done."""
        cfg = self.agent.cfg
        here = cfg.get("connection_id") or "current"
        self.pending.setdefault("model", cfg.get("model"))
        self.pending.setdefault("connection", here)       # a choice without one meant the connection in use then
        if cfg.get("reasoning_effort"):
            self.pending.setdefault("reasoning_effort", cfg["reasoning_effort"])
        if (model, connection) == (cfg.get("model"), here):
            return None
        try:
            # Commit a window edit against the displayed model before borrowing a queued route.
            if "session_window" in self.pending:
                self.configure("session_window", self.pending.pop("session_window"), between_turns=True)
            self.configure("model", model, connection, between_turns=True, session_only=True)
        except ControlError as exc:
            self.apply_pending()                         # the message comes back; the chat keeps its own choice
            return str(exc)
        return None

    def _turn_with_effort(self, message: str | Resume, images: list[tuple[str, bytes]], effort: str | None) -> bool:
        # A queued choice belongs to the whole turn, not to the session or messages queued while it runs.
        cfg = self.agent.cfg
        offered = session.model_efforts(cfg) if effort else []
        level = session.fit_effort(effort, offered) if offered else None
        if not level or level == cfg["reasoning_effort"]:
            return self.turn(message, images)
        with self.lock:
            self._chat_effort = cfg["reasoning_effort"]
            cfg["reasoning_effort"] = level
        try:
            return self.turn(message, images)
        finally:
            with self.lock:
                cfg["reasoning_effort"] = self._chat_effort
                self._chat_effort = None

    def _finish_checkout(self, completed: bool, branch_problem: str | None) -> dict | None:
        with self.lock:
            self.checkout_turn = None
            self.dispatches.clear()
            move, self.pending_checkout = self.pending_checkout, None
        with ExitStack() as locks:
            if move:
                # Keep the workbench/folder/controller order throughout the idle transition.
                locks.enter_context(self.workbench.lock)
                locks.enter_context(self.folder_lock)
            locks.enter_context(self.lock)
            return self._finish_work(branch_problem, move, completed)

    def _finish_work(self, branch_problem: str | None, move=None, completed: bool = False) -> dict | None:
        if self.tail:
            self.tail.set()
        if self.stopping:
            self.questions.clear()
        self.mine()
        if self.workflow_stage == "queued" and completed:
            try:
                workflow.queue_reply(self, pending=False)
            except (OSError, ValueError) as exc:
                branch_problem = str(exc)
        self.busy = False
        if move:
            can_switch = completed and not self.stopping and not self.waiting and not self.wait_message
            move_problem = move.finish(self, can_switch)
            branch_problem = branch_problem or move_problem
        self.stopping = False
        self.return_waiting()
        self.waiting.clear()
        self.deferred.clear()
        problem = self.apply_pending() or branch_problem
        # A bad task file must not prevent idle delivery. The flow reads it after we release the controller lock.
        state = self.state(sync_workflow=False)
        # A visible "Stopped" receipt must mean rewind is safe, not that cleanup is still busy.
        stopped, self._interrupted_event = self._interrupted_event, None
        if stopped is not None:
            self.emit({**stopped, "state": state})
        self.emit({"type": "idle", "state": state, **({"problem": problem} if problem else {})})
        return self._idle_task()

    def _idle_task(self) -> dict | None:
        # Capture membership before a concurrent delete can move this conversation to trash.
        return session._header(self.dir) if self.workbench and self.workflow_stage else None

    def return_waiting(self) -> None:
        # Only withdraw browser steers. The inbox can also contain shared `!` output for the next call.
        # Withdrawal takes the newest match, so walk backwards and restore the original order in the draft.
        unsent = deque()
        for entry in reversed(self.waiting):
            if entry["mode"] == "queue":
                text, files = self.deferred.pop()
                images = _draft_images(files)
            else:
                text = entry["text"]
                parts = entry["blocked"] if "blocked" in entry else self.agent.withdraw_pending(text)
                if parts is None:
                    continue
                images = _steer_images(entry, parts)
            unsent.appendleft((_shown(text)["text"], images))
        texts = [text for text, _ in unsent]
        images = [im for _, group in unsent for im in group]
        if self._interrupted_event is not None:
            # Stop drops shared shell output too, but only the person's own messages belong in the draft.
            shared = [text for text, _ in self.agent.take_pending()]
            texts[:0] = self._interrupted_event.get("give_back", [])
            images[:0] = self._interrupted_event.get("returned_images", [])
            self._interrupted_event.update(not_sent=texts + shared, give_back=texts, returned_images=images)
        elif unsent:
            self.emit({"type": "returned", "texts": texts, "images": images})

    def apply_pending(self) -> str | None:
        """The model or effort chosen while the turn ran, set now that it is over (what could not be, said)."""
        session.apply_conversation_settings(self.agent)
        pending, self.pending = self.pending, {}
        local, self.pending_session_only = self.pending_session_only, set()
        connection = pending.pop("connection", None)
        # The window belongs to the displayed model; effort and compaction follow the next model.
        order = {"session_window": 0, "model": 1}
        for key, value in sorted(pending.items(), key=lambda kv: order.get(kv[0], 2)):
            if key == "reasoning_effort":
                value = session.fit_effort(value, session.model_efforts(self.agent.cfg))
            try:
                self.configure(key, value, connection if key == "model" else None,
                               between_turns=True, session_only=key in local)
            except ControlError as exc:
                return str(exc)
        return None

    def turn(self, text: str | Resume, images: list[tuple[str, bytes]]) -> bool:
        self.agent.sync()                    # turns run meanwhile by another Freehand on this session come first
        session.apply_conversation_settings(self.agent)
        resuming = isinstance(text, Resume)
        asked = text if isinstance(text, str) else "Try again"
        # Extensions can fail to read user data. Do not publish a phantom turn or consume first-turn
        # context when even preparing the request failed.
        try:
            if resuming:
                index = replay.history_index(self.dir)
                command = index.question(self.dir, len(index.turns) - 1).get("command", {})
            else:
                command = _shown(asked).get("command", {})
            prompt = turn_prompt.compose(self, command=command)
        except (OSError, ValueError, ControlError) as exc:
            self.flow_handoff = None
            self.emit({"type": "turn_end", "status": "error", "summary": str(exc)})
            return False
        at, sent = len(self.agent.items), time.time()
        tools_before = self.agent.meta["tool_calls"]
        entry = {"items": at, "commit": None, "text": asked[:4000], "time": sent}
        if isinstance(asked, _CommandText):
            original = attachments.reference_titles(asked.display["text"])
            entry["command_title"] = session.clip_title(" ".join(original.split(maxsplit=1)).splitlines()[0])
        slot: int | None = None
        snap: dict[str, str | None] = {}

        def record(commit: str | None) -> None:
            with self.lock:
                snap["commit"] = commit
                # A retry has its own file boundary for offline edits, but no new rewindable message.
                if slot is None:
                    if not resuming:
                        self.save_messages(self.messages() + [{**entry, "commit": commit}])
                    return
                # The reply finished first. Only fill in its own placeholder, never a later message's.
                if commit and not resuming:
                    records = self.messages()
                    if slot < len(records) and records[slot] == entry:
                        records[slot]["commit"] = commit
                        self.save_messages(records)
            if commit:
                self.snaps.finish(commit, commit)

        def finish_text() -> None:
            # Whichever finishes last closes the checkpoint. No command ran, so later edits are never this turn's.
            nonlocal slot
            with self.lock:
                if "commit" not in snap:
                    # Session ordering and rewind need this message as soon as the reply goes idle.
                    records = self.messages()
                    slot = len(records)
                    if not resuming:
                        self.save_messages(records + [entry])
                commit = snap.get("commit")
            if commit:
                self.snaps.finish(commit, commit)

        ready = None
        parts = [image_part(data) for _, data in images]

        def recorded() -> None:
            nonlocal ready
            # Replies can finish before their checkpoints. Commands still wait for their own checkpoint.
            ready = self.snaps.checkpoint_async(asked.splitlines()[0][:80], record, after=self._last_snap)
            self._last_snap = self.agent.tools_gate = ready
            if not resuming:
                self.fresh = False
                self.mcp_refresh = None
            if images:
                pictures = replay.store_turn_images(self.dir, [data for (_, data), part in zip(images, parts) if part])
                self.emit({"type": "stored_images", "n": self.asked_count() - 1, "pictures": pictures})

        if isinstance(text, str):
            trusted = self.agent.cfg.get("project_instructions", True) is not False
            if not self.fresh and self.mcp_refresh is not None:
                text = self.mcp_refresh + "\n\n" + text
            prefix = interactive_context(self.agent, self.cwd, fresh=self.fresh, project=trusted,
                                         mcp_names=self.mcp_names)
            text = prefix + text
            if isinstance(asked, _CommandText):
                text = _CommandText(text, asked.display)
        t0 = time.time()
        kept: dict[str, Any] | None = None

        def stopped() -> None:
            # Run by submit() while it still holds the session lock: saved after that, this could replace the turn
            # another window had started meanwhile.
            # The part of a reply on screen when it was stopped stays in the conversation, for the model too: what
            # the person read and answers is what the model goes on from. A call that had ended put its own there.
            nonlocal kept
            cut = self._said.strip() if len(self.agent.items) == self._said_at else ""
            kept = said_item(self.agent.provider.name, cut) if cut else None
            if kept:
                self.agent.journal("assistant", text=cut)
            self.agent.interrupted()
            if kept:
                self.agent.items.append(kept)
                self.agent.save_transcript()
                self.agent.save_meta()

        base_prompt = self.agent.prompt
        status = ""
        try:
            self.agent.turn_recorded = recorded
            self.agent.prompt = prompt
            status, summary = self.agent.submit(text, [p for p in parts if p], clear_cancel=False, on_cancel=stopped)
        except (Cancelled, KeyboardInterrupt):
            self._said = ""
            # Never block stop on an unfinished initial snapshot, and skip diffing when no tool ran in this turn.
            if ready is not None:
                if ready.is_set() and self.agent.meta["tool_calls"] > tools_before:
                    self.report_changes(snap.get("commit"))
                else:
                    finish_text()
            self._interrupted_event = {"type": "turn_end", "status": "interrupted", "summary": "", "kept": bool(kept)}
            if ready is None and not resuming:
                self._interrupted_event.update(give_back=[_shown(asked)["text"]], returned_images=_draft_images(images))
            return False
        except SessionBusy:
            # taken by another process just now: the message was not sent, and goes back to the input
            self.elsewhere = True
            unsent = [] if resuming else [_shown(asked)["text"]]
            self.emit({"type": "turn_end", "status": "error", "not_sent": unsent, "give_back": unsent,
                       "returned_images": _draft_images(images),
                       "summary": "The model is working on this session in another Freehand window or terminal; "
                                  "your message was not sent."})
            return False
        except Exception as exc:  # noqa: BLE001
            if ready is not None:
                ready.wait()
                self.report_changes(snap.get("commit"))
            self.emit({"type": "turn_end", "status": "error", "summary": repr(exc)})
            return False
        finally:
            self.agent.turn_recorded = None
            self.agent.prompt = base_prompt
            self.flow_handoff = None
            self.agent.tools_gate = None
            self.questions.finish_turn(status in ("replied", "done"))
        if self.agent.meta["tool_calls"] > tools_before:
            ready.wait()
            self.report_changes(snap.get("commit"))
        else:
            finish_text()
        elapsed_s = round(time.time() - t0, 1)
        self.emit({"type": "turn_end", "status": status, "turn": self.agent.meta["turn"],
                   "summary": summary if status != "replied" else "",
                   "elapsed_s": elapsed_s})
        hooks.run_event("post_turn", {"session": self.dir.name, "cwd": str(self.cwd), "status": status,
                                      "elapsed_s": elapsed_s}, cwd=self.cwd, blocking=False)
        if status in ("replied", "done") and not self.titling and session.auto_titles():
            self.titling = True                           # one try per session opened: a failed one is not repeated
            threading.Thread(target=self.name, name="freehand-title", daemon=True).start()
        return status in ("replied", "done")

    def report_changes(self, commit: str | None) -> None:
        """After a turn: which files it changed, kept in the journal so the conversation shows it again later."""
        if not commit or self.snaps.disabled:
            return
        try:
            found = self.snaps.diff(commit, max_chars=0)
            self.snaps.finish(commit, found["to"])
        except SnapshotError:
            return
        if found["files"]:
            self.agent.journal("changes", files=found["files"][:200], commit=commit, to=found["to"])
            self.emit({"type": "changes", "files": found["files"][:200], "commit": commit, "to": found["to"]})

    def messages(self, turns: int | None = None) -> list[dict[str, Any]]:
        return self.snaps.messages(turns)

    def save_messages(self, records: list[dict[str, Any]]) -> None:
        """messages.json, as the terminal interface keeps it: what a rewind and an undo go back to."""
        session._atomic_write_json(self.dir / "messages.json", records)

    def interrupt(self) -> None:
        with self.lock:
            shell = None if self.shell_proc is None else list(self.shell_proc)
            if self.shell_cancel is not None:
                self.shell_cancel.set()
        if shell is not None:
            if shell:
                inputs.stop_shell(shell[0])
            return
        with self.lock:
            if not self.busy:
                return
            first = not self.stopping
            self.stopping = True
            self.questions.clear()
        if first:
            self.emit({"type": "stopping"})
        self.agent.cancel()

    def _wait_snapshot(self) -> None:
        snap = self._last_snap
        if snap is not None:
            snap.wait()

    def _check_open(self) -> None:
        # A request can have resolved the controller just before another tab moved it to Trash.
        if self.closed:
            raise ControlError("This conversation is closed. Refresh the conversation list.")

    @contextmanager
    def lock_for_removal(self) -> Iterator[None]:
        # Never queue behind a restore, a send or a checkout switch. In particular, switches take the
        # workbench first, so attempting it last here is safe only with a non-blocking acquisition.
        busy = "The conversation or workspace is busy. Please try again shortly."
        with ExitStack() as stack:
            def take(lock) -> None:
                if not lock.acquire(blocking=False):
                    raise ControlError(busy)
                stack.callback(lock.release)

            take(self.folder_lock)
            take(self.lock)
            self._check_open()
            if self.busy or self.elsewhere or self.shell_proc is not None or self.waiting or self.deferred:
                raise ControlError(busy)
            # Text-only turns can finish first. The checkpoint callback still needs self.lock to save its record.
            if self._last_snap is not None and not self._last_snap.is_set():
                raise ControlError("The file checkpoint is still being saved. Please try again shortly.")
            if self.workbench is not None:
                take(self.workbench.lock)
                if self.workflow_stage == "running":
                    take(self.workbench.hub.workflow.lock)
            # Another process can still be writing after its session lock has been released.
            try:
                stack.enter_context(session.checkpointing(self.dir, exclusive=True))
            except RuntimeError as exc:
                raise ControlError(str(exc)) from None
            yield

    def idle(self) -> None:
        if self.busy:
            raise ControlError("This waits until the model is done.")

    # ---- the person's own commands -------------------------------------------------------------------------------- #
    def switch_worktree(self, source: Path, target: Path, branch: str, *, saved: bool = False) -> dict[str, Any]:
        """Rebind this idle conversation in place, preserving the agent, its transcript and SSE listeners."""
        with self.folder_lock, self.lock:
            return self._switch_locked(source, target, branch, saved=saved)

    def _switch_locked(self, source: Path, target: Path, branch: str, *, saved: bool = False,
                       selection: dict | None = None) -> dict[str, Any]:
        """Caller holds folder_lock and lock, including when completing a turn."""
        self._check_open()
        self.idle()
        if self.elsewhere or self.shell_proc is not None or self.waiting or self.deferred or self.wait_message:
            raise ControlError("Wait for this conversation and its shell commands to finish first.")
        if self._last_snap is not None and not self._last_snap.is_set():
            raise ControlError("Wait for the file checkpoint to finish first.")
        try:
            with self.session_lock():
                if saved:
                    reopen_checkout.resume_workdir(self, source, target)
                else:
                    self._move_workdir(source, target, branch, selection=selection)
        except (OSError, ValueError) as exc:
            raise ControlError("Could not save the new working folder.", detail=str(exc)) from None
        state = self.state()
        self.emit({"type": "worktree", "state": state})
        return state

    def _move_workdir(self, source: Path, target: Path, branch: str, *, selection: dict | None = None) -> None:
        metadata, config = self.dir / "session.json", self.dir / "config.json"
        info = json.loads(osutil.read_text(metadata))
        cfg = json.loads(osutil.read_text(config))
        if (not isinstance(info, dict) or not isinstance(cfg, dict) or info.get("cwd") != str(self.cwd)
                or cfg.get("workdir") != str(source) or self.snaps.workdir.resolve() != source):
            raise ControlError("The conversation folder changed. Reload before switching worktrees.")
        project = session.project_path(info)
        if not project:
            raise ControlError("Choose a project conversation first.")
        original = info.copy()
        info.update(cwd=str(target), project=project)
        conversation_branch.assigned(self.dir, source)
        assigned = conversation_branch.current(target)
        if target == Path(project).resolve():
            info.pop("worktree", None)
        else:
            info["worktree"] = {"branch": branch, "base": ""}
        snaps = Snapshots(self.dir, target)
        self.snaps.bind_workdir()
        from freehand import checkout_guard
        with checkout_guard.binding(target):
            session._atomic_write_json(config, {**cfg, "workdir": str(target)})
            try:
                session._atomic_write_json(metadata, info)
                try:
                    if assigned is not None:
                        conversation_branch.save(self.dir, target, assigned, moved_from=source, selection=selection)
                except (ControlError, OSError):
                    session._atomic_write_json(metadata, original)
                    raise
            except (ControlError, OSError):
                session._atomic_write_json(config, cfg)
                raise
        self._use_workdir(target, snaps)

    def _use_workdir(self, target: Path, snaps: Snapshots) -> None:
        self.cwd = target
        self.agent.cfg["workdir"] = str(target)
        self.snaps = snaps
        self._file_reverts.clear()
        hooks.attach(self.agent, self.dir, target, starting=False)

    def shell(self, command: str, share: bool = True) -> dict[str, Any]:
        """`!command`: run in the person's shell, in the working directory; the model gets the output with the next
        message unless *share* is off. The words the model reads are the terminal interface's."""
        command = command.strip()
        if not command:
            raise ControlError("There is no command.")
        box: list[Any] = []
        cancel = threading.Event()
        with self.lock:
            self._check_open()
            self.check_input()
            if share and self.workflow_stage:
                self.idle()
            if self.shell_proc is not None:
                raise ControlError("A shell command is already running. Stop it before starting another.")
            self.invalidate_suggestion()
            self.shell_proc, self.shell_cancel = box, cancel

        def started(proc: Any) -> None:
            with self.lock:
                box.append(proc)
            if cancel.is_set():
                inputs.stop_shell(proc)

        try:
            self.emit({"type": "shell_start", "command": command})
            limit = int(self.agent.cfg.get("tool_output_max_chars") or 40000)
            rc, output = inputs.run_shell(command, self.cwd, limit, started=started)
        finally:
            with self.lock:
                self.shell_proc = self.shell_cancel = None
        if box and inputs.stopped(box[0]):
            output += "\n[stopped]"
        if share:
            shared = f"I ran this command myself:\n$ {command}\n{output.rstrip()}\n[exit {rc}]"
            with self.lock:
                if self.busy and self.workflow_stage:
                    share = False  # A turn started while the command was running.
                elif self.busy:
                    self.agent.queue_message(shared)
                else:
                    try:
                        self.agent.add_user_context(shared)
                    except SessionBusy:
                        # another window runs a turn of this session: its transcript is not this one's to write now
                        share, self.elsewhere = False, True
                    else:
                        self.mine()
        event = {"type": "shell", "command": command, "rc": rc, "output": clip(output.rstrip("\n")), "shared": share}
        self.emit(event)
        return event

    def changes(self, commit: str | None = None, to: str | None = None) -> dict[str, Any]:
        """A diff of the working directory: between two checkpoints of a turn, or (with neither) since the person's
        last message, which is what undo() would put back."""
        self._wait_snapshot()
        if self.snaps.disabled:
            return {"off": self.snaps.disabled, "files": [], "patch": "", "label": ""}
        label = ""
        if commit is None:
            entries = self.snaps.entries()
            if not entries:
                return {"files": [], "patch": "", "label": ""}
            commit, label = entries[-1]["commit"], entries[-1]["label"]
        try:
            return {**self.snaps.diff(commit, to), "label": label}
        except SnapshotError as exc:
            raise ControlError("The saved checkpoint for these changes could not be read, so they cannot be shown "
                               "here. The Git panel still shows the folder's uncommitted changes.",
                               detail=str(exc)) from None

    def undo(self, commit: str | None = None) -> dict[str, Any]:
        """Put the files back as they were before the person's last message; the model is told with the next one."""
        self.idle()
        self.invalidate_suggestion()
        self._wait_snapshot()
        if self.snaps.disabled:
            raise ControlError(self.snaps.disabled)
        try:
            undone = self.snaps.undo(require_end=True, expected=commit)
        except SnapshotError as exc:
            raise ControlError(f"The files could not be restored: {exc}") from None
        if not undone:
            if commit is not None:
                raise ControlError("The checkpoint changed. Review the latest changes and try again.")
            raise ControlError("Nothing to undo in this session.")
        last, done = undone
        if done:
            files = ", ".join(p for _, p in done[:20]) + (f" and {len(done) - 20} more" if len(done) > 20 else "")
            self.agent.notes.append(f"[harness] the user undid the file changes made since their message "
                                    f"“{last['label']}”; these files are back to their earlier state: {files}.")
        return {"label": last["label"], "files": [{"status": s, "path": p} for s, p in done]}

    def revert_files(self, paths: list[str], commit: str | None = None, to: str | None = None) -> dict[str, Any]:
        """Unlike undo, restore the entire selected files, including any edits made after the turn."""
        self.idle()
        self.invalidate_suggestion()
        self._wait_snapshot()
        if self.snaps.disabled:
            raise ControlError(self.snaps.disabled)
        entries = self.snaps.entries()
        if not entries:
            raise ControlError("There is no checkpoint to put these files back to.")
        last = entries[-1]
        if commit is not None and last["commit"] != commit:
            raise ControlError("The checkpoint changed. Review the latest changes and try again.")
        try:
            before, done = self.snaps.restore_selected(last["commit"], paths, expected=to)
        except SnapshotError as exc:
            raise ControlError(f"The files could not be restored: {exc}") from None
        if done:
            self._file_reverts[before] = (last["commit"], [p for _, p in done])
            if len(self._file_reverts) > 16:
                del self._file_reverts[next(iter(self._file_reverts))]
            files = ", ".join(p for _, p in done[:20]) + (f" and {len(done) - 20} more" if len(done) > 20 else "")
            self.agent.notes.append(f"[harness] the user undid the file changes made since their message "
                                    f"“{last['label']}”; these files are back to their earlier state: {files}.")
        return {"label": last["label"], "files": [{"status": s, "path": p} for s, p in done],
                "recovery": before if done else None}

    def cut_point(self, record: dict[str, Any] | None, text: str, nth: int) -> int | None:
        """Where the transcript goes back to: before the message's item. None when a context edit took it out."""
        items, snippet = self.agent.items, text.strip()[:200]
        found = [i for i, item in enumerate(items) if snippet and snippet in ui.user_item_text(item)]
        if record is not None:
            at = int(record.get("items") or 0)
            if any(at <= i <= at + 2 for i in found):
                return at
        return found[min(nth, len(found) - 1)] if found else None

    def _local_record(self, record: dict) -> dict:
        if "worktree_commits" in record:
            return dict(record, commit=record["worktree_commits"].get(str(self.snaps.workdir.resolve())))
        return record

    def rewind_preview(self, n: int) -> dict[str, Any]:
        self.idle()
        count = self.asked_count()
        records = self.messages(count)
        if not 0 <= n < count:
            raise ControlError("There is no such message to go back to.")
        at = n - (count - len(records))
        record = self._local_record(records[at]) if 0 <= at < len(records) else None
        if self._last_snap is not None and not self._last_snap.is_set():
            return {"files": [],
                    "off": "The file checkpoint is still being saved. Only the conversation will be undone."}
        if (self.snaps.disabled or not record or not record.get("commit")
                or not self.snaps.has_checkpoint(record["commit"])):
            return {"files": [], "off": self.snaps.disabled or "No saved file checkpoint for this message."}
        try:
            return {"files": self.snaps.preview_restore_to(record["commit"])}
        except SnapshotError as exc:
            return {"files": [], "off": str(exc)}

    def rewind(self, n: int, what: str, force: bool = False) -> dict[str, Any]:
        """Back to before the person's message number *n*: the "conversation", the "code", or "both". Returns the
        message's text, for the input, and the files whose changes by someone else *force* overwrote (put_back()
        restores them)."""
        self.idle()
        self.invalidate_suggestion()
        code, talk = what in ("code", "both"), what in ("conversation", "both")
        if code:
            self._wait_snapshot()
        shown = self.asked()
        if not 0 <= n < len(shown) or what not in ("conversation", "code", "both"):
            raise ControlError("There is no such message to go back to.")
        records = self.messages(len(shown))
        offset = len(shown) - len(records)                 # records line up with the newest messages
        record = self._local_record(records[n - offset]) if 0 <= n - offset < len(records) else None
        firsts = [(e["text"].strip().splitlines() or [""])[0] for e in shown]
        text = shown[n]["text"]
        cut = self.cut_point(record, text, sum(1 for f in firsts[:n] if f == firsts[n]))
        changes: list[tuple[str, str]] = []
        if talk and cut is None:
            raise ControlError("A context edit took this message out of the transcript; only the files can go back.")
        overwritten: list[str] = []
        if (code and record and record.get("commit") and not self.snaps.disabled
                and self.snaps.has_checkpoint(record["commit"])):
            try:
                changes = self.snaps.restore_to(record["commit"], require_end=True, force=force)
                overwritten = self.snaps.overwritten[1] if self.snaps.overwritten else []
            except SnapshotError as exc:
                raise ControlError(f"The files could not be restored: {exc}") from None
        if not talk and not changes:
            raise ControlError("The files have not changed since this message.")
        if talk and cut is not None:
            with self.lock:
                # Re-read under record()'s lock: a checkpoint may just have filled an earlier placeholder.
                with self.snaps.rewind_index(self.messages(len(shown))[:max(n - offset, 0)]):
                    self.agent.cut_items(cut)
                    self.agent.save_transcript()
                    self.questions.clear()
                    self.agent.meta.update(status="idle", finish_summary=None)
                    self.agent.journal("rewind", users=n)
                    self.agent.save_meta()
                    self.mine()
            self.fresh = self.fresh or cut == 0
        elif code and changes:
            more = f" and {len(changes) - 20} more" if len(changes) > 20 else ""
            listing = ", ".join(p for _, p in changes[:20]) + more
            self.agent.notes.append(f"[harness] the user put the files back as they were before their message "
                                    f"“{firsts[n][:80]}”: {listing}.")
        restored = shown[n].get("display") or {"text": text}
        return {**(restored if talk else {"text": ""}), "files": len(changes) if code else 0, "conversation": talk,
                "overwritten": overwritten}

    def put_back(self, recovery: str | None = None) -> dict[str, Any]:
        """Put back changes replaced by a single-file revert or forced rewind."""
        self.idle()
        self.invalidate_suggestion()
        self._wait_snapshot()
        expected = None
        if recovery is not None:
            if recovery not in self._file_reverts:
                raise ControlError("This file recovery is no longer available.")
            before = recovery
            expected, paths = self._file_reverts[recovery]
        elif self.snaps.overwritten:
            before, paths = self.snaps.overwritten
        else:
            raise ControlError("There are no overwritten changes to put back.")
        try:
            _, done = self.snaps.restore_selected(before, paths, expected=expected)
        except SnapshotError as exc:
            raise ControlError(f"The files could not be restored: {exc}") from None
        if recovery is not None:
            self._file_reverts.pop(recovery, None)
        else:
            self.snaps.overwritten = None
        if done:
            files = ", ".join(p for _, p in done[:20]) + (f" and {len(done) - 20} more" if len(done) > 20 else "")
            self.agent.notes.append(f"[harness] the user put back their own changes to these files: {files}.")
        return {"files": [{"status": s, "path": p} for s, p in done]}

    def branch(self, n: int) -> Path:
        """A new session holding this one up to the end of the turn the person's message number *n* started: the
        transcript, the journal it is shown from, the images and the file snapshots. This session is left as it is,
        and so are the files in the folder: both sessions work on them."""
        if self.busy:
            raise ControlError("This waits until the model is done.")
        self._wait_snapshot()
        shown = self.asked()
        if not 0 <= n < len(shown):
            raise ControlError("There is no such reply to branch from.")
        records = self.messages(len(shown))
        offset = len(shown) - len(records)                 # records line up with the newest messages
        items, kept = list(self.agent.items), records[:max(n + 1 - offset, 0)]
        checkpoints = self.snaps._all_entries()
        if n + 1 < len(shown):                             # a reply before the last: cut before the next message
            nxt = n + 1
            record = records[nxt - offset] if 0 <= nxt - offset < len(records) else None
            firsts = [(e["text"].strip().splitlines() or [""])[0] for e in shown]
            cut = self.cut_point(record, shown[nxt]["text"], sum(1 for f in firsts[:nxt] if f == firsts[nxt]))
            if cut is None:
                raise ControlError("A context edit took the next message out of the transcript, so the conversation "
                                   "cannot be cut after this reply.")
            items = items[:cut]
            # The snapshot index groups entries by worktree, not turn. Retries have no message of their own;
            # a retained message's background checkpoint may finish after the next question was sent.
            commits = {oid for r in kept for oid in (r.get("commit"), *r.get("worktree_commits", {}).values())}
            before = record.get("time", 0) if record else 0
            checkpoints = [e for e in checkpoints if e["commit"] in commits or e["time"] < before]
        d = conversation_tree.child(self.dir, self.cwd)
        for name in ("config.json", "prompt.md"):
            if (self.dir / name).exists():
                shutil.copy2(self.dir / name, d / name)
        for name in ("images", imagefiles.DIRECTORY, "snapshots.git"):
            if (self.dir / name).is_dir():
                shutil.copytree(self.dir / name, d / name)
        (d / "log").mkdir(exist_ok=True)
        session.copy_journal(self.dir, d)
        if n + 1 < len(shown):                             # what came after, taken back as a rewind takes it back
            with open(d / "log" / "journal.jsonl", "a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": round(time.time(), 3), "turn": self.agent.meta.get("turn", 0),
                                    "kind": "rewind", "users": n + 1}) + "\n")
        session._atomic_write_json(d / "messages.json", kept)
        if checkpoints:
            session._atomic_write_json(d / "snapshots.json", checkpoints)
        (d / ".state").mkdir(exist_ok=True)
        meta = {**self.agent.meta, "status": "idle", "finish_summary": None}
        session._atomic_write_json(d / ".state" / "meta.json", meta)
        copy = Agent(d)                                    # writes the transcript with its hash and last good copy
        copy.log_to_stderr = False
        copy.start()
        copy.items = items
        copy.save_transcript()
        copy.save_meta()
        title = session.info(self.dir).get("title") or "Untitled"
        session.set_title(d, title if title.endswith("(branch)") else f"{title} (branch)")
        return d

    IMAGE_FILE_MAX = 20_000_000

    def reply_image_path(self, raw: str, turn: str) -> Path | None:
        if not turn.isascii() or not turn.isdecimal() or len(turn) > 16:
            return None
        # Each model call has its own journal turn. A later chart can reuse the same temporary filename.
        # Keep these with the blobs copied by a fork, never among the numbered user attachments.
        folder = self.dir / imagefiles.DIRECTORY
        saved = folder / f"reply-{turn}-{hashlib.sha256(raw.encode()).hexdigest()}"
        return None if osutil.is_link(folder) or osutil.is_link(saved) else saved

    def reply_image(self, raw: str, turn: str) -> tuple[bytes, str]:
        """Freeze only inline images actually requested by the page, not file previews or Markdown examples."""
        from freehand.server import ApiError
        saved = self.reply_image_path(raw, turn)
        if saved is None:
            return self.image_file(raw)
        folder = saved.parent
        try:
            if saved.is_file():
                return self.image_file(str(saved))
        except (OSError, ApiError):  # A damaged snapshot can be replaced if the original is still there.
            pass
        data, kind = self.image_file(raw)
        try:
            folder.mkdir(mode=0o700, exist_ok=True)
            if osutil.is_link(folder):
                return data, kind
            file = tempfile.NamedTemporaryFile(dir=folder, delete=False)
            try:
                with file:
                    file.write(data)
                osutil.replace(file.name, saved)
            finally:
                Path(file.name).unlink(missing_ok=True)
        except OSError:
            pass  # A read-only session must still display the original image.
        return data, kind

    def image_file(self, raw: str) -> tuple[bytes, str]:
        """An image the model shows in a reply (`![...](path)`): read for the page, but only an image (by its bytes),
        and only from the working directory, its Git worktrees, the session or the temp directories, so a reply
        cannot put an unrelated file of the machine on the page."""
        from freehand.runtime.agent import image_mime
        from freehand.server import ApiError, resolve_reply_file
        try:
            path = resolve_reply_file(self, Path(raw.removeprefix("file://")).expanduser())
        except (ApiError, OSError, RuntimeError, ValueError):
            raise ApiError(404, "No such image here.") from None
        if path.stat().st_size > self.IMAGE_FILE_MAX:
            raise ApiError(413, "The image is too large to show.")
        data = path.read_bytes()
        kind = image_mime(data)
        if not kind:
            raise ApiError(404, "That is not an image.")
        return data, kind

    def context(self) -> dict[str, Any]:
        """The transcript the model edits, item by item, for looking at: nothing here changes it."""
        rows = [item_summary(item) for item in self.agent.items]
        total = sum(r["chars"] for r in rows) or 1
        tokens = self.agent.meta.get("last_context_tokens") or 0
        for r in rows:                               # the API counts tokens for the whole; an item gets its share
            r["tokens"] = round(tokens * r["chars"] / total) if tokens else round(r["chars"] / 4)
        return {"items": rows, "tokens": tokens, "window": self.agent.cfg.get("context_window"),
                "path": str(self.dir / "transcript.json")}

    def enable_trusted_project_instructions(self) -> None:
        """A manual command refresh can opt this conversation into its project's current trust."""
        with self.folder_lock, self.lock:
            if self.agent.cfg.get("project_instructions") is not False:
                return
            project = session.project_path(session._header(self.dir))
            if not project or session.trust(Path(project)) is not True:
                return
            if self.cwd != Path(project) and session.trust(self.cwd) is False:
                return
            self._save_config({"project_instructions": True})

    def _save_config(self, changes: dict[str, Any]) -> None:
        cfg = json.loads(osutil.read_text(self.dir / "config.json"))
        if "compaction" in changes:
            cfg.pop("compaction_percent", None)
        cfg.update(changes)
        session._atomic_write_json(self.dir / "config.json", cfg)
        if "compaction" in changes:
            self.agent.cfg.pop("compaction_percent", None)
        self.agent.cfg.update(changes)

    def move(self, connection: Any, model: Any) -> None:
        """Continue this conversation on *model* of another saved connection."""
        from freehand import connections
        from freehand.workbench import WorkbenchError
        if not isinstance(model, str) or not model:
            raise ControlError("model cannot be set here.")
        try:
            changes, removed = connections.session_route(
                connection, model, Path(self.agent.cfg.get("workdir") or self.cwd),
                self.agent.cfg.get("reasoning_effort"))
            with self.lock, self.session_lock():
                connections.move_session(self.agent, changes, removed)
        except (WorkbenchError, ValueError, OSError) as exc:
            raise ControlError(str(exc)) from None
        self.mine()                                  # the move is journaled

    def edit_compaction(self, changes: Any, threshold_model: str | None) -> None:
        # Another window can edit the same budget while a model switch waits for the next turn.
        with self.lock:
            try:
                value = compaction_settings.edit(self.agent.cfg, self.pending, changes, threshold_model)
            except ValueError as exc:
                raise ControlError(str(exc)) from None
            self.configure("session_compaction", value)

    def configure(self, key: str, value: Any, connection: Any = None, *,
                  between_turns: bool = False, session_only: bool = False) -> None:
        """The model or the reasoning effort of this session (and, like /model, of new ones). Chosen while the model
        works, it is set when the turn is over: a turn does not change model halfway. A model of another saved
        *connection* moves this conversation there; the default for new conversations stays what it was."""
        if key != "model" or connection == (self.agent.cfg.get("connection_id") or "current"):
            connection = None
        # A flow edit validates against the destination connection, not the one finishing this turn.
        if key == "reasoning_effort" and not (session_only and self.busy and not between_turns):
            model = self.pending.get("model") or self.agent.cfg.get("model")
            offered = session.model_efforts(self.agent.cfg, model)
            if value not in offered:
                raise ControlError(f"{model} takes the effort {ui.efforts_text(offered)}." if offered
                                   else f"The reasoning effort of {model} cannot be set.")
        if key in session.CONVERSATION_DEFAULTS:
            if type(value) is not bool:
                raise ControlError(f"{key} must be true or false.")
            session.save_setting(key, value)
            self.refresh_conversation_settings()
            return
        if key in ("read_only", "input_locked"):
            if type(value) is not bool:
                raise ControlError(f"{key} must be true or false.")
        elif key == "session_window":
            if value is not None and (type(value) is not int or not 1 <= value <= 100_000_000):
                raise ControlError("Invalid context_window token limit.")
        elif key in ("compaction", "session_compaction"):
            try:
                value = compaction_settings.validate(value)
            except ValueError as exc:
                raise ControlError(str(exc)) from None
        elif key not in ("model", "reasoning_effort") or not isinstance(value, str) or not value:
            raise ControlError(f"{key} cannot be set here.")
        with self.lock:
            if key in ("read_only", "input_locked"):
                self.idle()
                if self.elsewhere or self.locked_elsewhere():
                    raise ControlError("The model is working on this session elsewhere.")
                locked = key == "input_locked" and value
                modes = {"read_only": key == "read_only" and value, "input_locked": locked}
                if locked:
                    from freehand import scheduler
                    scheduler.revoke(self.dir.name)
                self._save_config(modes)
                self.agent.load_prompt()
                self.emit({"type": "input_mode", **modes})
                return
            if self.busy and not between_turns:
                if key in ("compaction", "session_compaction"):
                    # Both controls edit the same setting; the last choice also determines its scope.
                    self.pending.pop("compaction" if key == "session_compaction" else "session_compaction", None)
                if session_only:
                    self.pending_session_only.add(key)
                else:
                    self.pending_session_only.discard(key)
                self.pending[key] = value
                if key == "model":                   # the connection belongs to the model chosen last
                    self.pending.pop("connection", None)
                    if connection:
                        self.pending["connection"] = connection
                return
        self.suggestions.cancel()
        if connection:
            self.move(connection, value)
            return
        if key == "session_window":
            self._save_config(context_limits.set_window(self.agent.cfg, value, session.context_window))
            return
        if key in ("compaction", "session_compaction"):
            native = compaction_settings.for_window(value, self.agent.cfg.get("context_window"))
            self._save_config({"compaction": native})
            if key == "compaction":
                session.save_setting(key, value)
            return
        changes: dict[str, Any] = {key: value}
        if key == "model":
            gw = self.agent.cfg.get("gateway")
            route = session.gateway_route(value, gw) if gw else None
            if route and route["provider"] != self.agent.provider.name:
                try:                                 # e.g. GPT -> Claude through one gateway: another transcript format
                    self.agent.switch_api(value, **route)
                except ValueError as exc:
                    raise ControlError(str(exc)) from None
                changes.update(route)
            changes.update(session.model_changes(self.agent.cfg, value))
        self._save_config(changes)
        self.mine()                                  # a switch of API is journaled
        if key in ("model", "reasoning_effort"):
            if not session_only:
                session.save_session_setting(self.agent.cfg, key, value)
        else:
            session.save_setting(key, value)
