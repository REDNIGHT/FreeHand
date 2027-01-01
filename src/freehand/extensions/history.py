"""Bounded desktop journal index, timeline navigation and lazy tool output. No live controller required."""
from __future__ import annotations

import codecs
import hashlib
import json
import os
import threading
from array import array
from bisect import bisect_left
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, BinaryIO, Iterator, NamedTuple

from freehand import export, questions, ui
from freehand.extensions import history_store
from freehand.control_events import OUTPUT_MAX, ControlError, clip, edit_event


def assistant_records(controller) -> Iterator[dict[str, Any]]:
    # Streaming events can omit replies. The last model call starts after earlier turns and tool calls.
    with (controller.dir / 'log' / 'journal.jsonl').open('rb') as stream:
        stream.seek(controller._reply_start)
        for line in stream:
            record = json.loads(line)
            if record.get('kind') == 'assistant':
                yield record


def display_text(ev: dict[str, Any]) -> str:
    return ev["display"]["text"] if ev.get("display") else export.user_text(str(ev.get("text") or ""))


def history(d: Path, *, lazy: bool = False) -> list[dict[str, Any]]:
    """The session so far as the events an interface shows, from its journal. "at" is when each happened, where the
    journal says: how long a turn took is read from it."""
    return display_events(export.timeline(d, pictures=True), lazy, 0)


def display_events(entries: Iterator[dict[str, Any]], lazy: bool, asked: int) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for e in entries:
        k = e["kind"]
        if k == "user":
            entry = {"type": "user", "text": e["text"], "queued": bool(e.get("queued")), "images": e.get("images", 0),
                     "at": e.get("ts"), "pictures": e["pictures"]}
            if display := e.get("display"):
                entry.update(text=display["text"], command=display["command"])
            if not e.get("queued"):
                entry["n"] = asked               # which of the person's messages this is: what a rewind names
                asked += 1
            out.append(entry)
        elif k == "shared":
            out.append({"type": "shared", "text": clip(e["text"])})
        elif k == "assistant":
            out.append({"type": "assistant", "text": e["text"], "at": e.get("ts"), "turn": e.get("turn")})
        elif k == "reasoning":
            out.append({"type": "thought", "text": e["text"], "at": e.get("ts")})
        elif k == "finish":
            out.append({"type": "finish", "summary": e["summary"], "at": e.get("ts")})
        elif k == "edit":
            keys = ("tokens_before", "tokens_after_est", "before", "after", "viewed", "images_before", "images_after")
            out.append(edit_event({key: e.get(key) for key in keys}, bool(e.get("you"))))
        elif k in ("compaction", "compaction_failed"):
            out.append({"type": "compaction", "note": ui.compaction_note(e)})
        elif k == "interrupt":
            if out and out[-1]["type"] == "assistant":
                out[-1]["cut"] = True                    # what the model was writing when it was stopped
            out.append({"type": "interrupt", "at": e.get("ts")})
        elif k == "refusal":
            out.append({"type": "turn_end", "status": "stopped_refusal", "summary": ""})
        elif k == "turn_resume":
            out.append({"type": k, "at": e.get("ts")})
        elif k == "turn_end":
            out.append({"type": k, "status": e["status"], "summary": e["summary"], "at": e.get("ts"),
                        "turn": e.get("turn")})
        elif k == "merge_success":
            out.append({"type": k, "merge": e["merge"], "at": e["ts"]})
        elif k == "remote_result":
            out.append({"type": k, "transfer": e["transfer"], "at": e["ts"]})
        elif k == "changes":
            out.append({"type": "changes", "files": e["files"], "commit": e.get("commit"), "to": e.get("to")})
        elif k in ("bash", "switch_worktree", "apply_patch", "view_image", "request_user_input"):
            r = e.get("result") or {}
            args = e["args"] if "_truncated" not in e["args"] else {"command": e["args"]["_truncated"]}
            entry = {"type": "tool", "name": k, "args": args, "done": bool(r), "ok": True, "status": "",
                     "at": r.get("ts")}
            if k == "bash" and r:
                took = f"{float(r.get('duration_s') or 0):.1f}s"
                ok = r.get("exit_code") == 0 and not r.get("killed")
                if lazy:
                    entry["_file"] = r.get("output")
                else:
                    entry["output"] = clip(export.bash_output(e).rstrip("\n"))
                entry.update(ok=ok,
                             status=(f"killed after {took}" if r.get("killed") else took if ok
                                     else f"exit {r.get('exit_code')} · {took}"))
            elif k == "request_user_input" and r:
                entry["status"], entry["output"] = questions.receipt(r["result"])
                entry["answers"] = questions.answered(r["result"])
                entry["request"] = questions.pending_id(r["result"])
                entry["asked_at"] = e.get("called")
            elif k == "switch_worktree" and r:
                entry.update(ok=r["ok"], output=r["text"])
            elif not r:
                entry.update(ok=False, status="stopped" if e.get("stopped") else "no result")
            out.append(entry)
    return out


# The upstream history=recent API pages by whole turns. Only clients using that API populate this cache;
# the desktop page=recent API below can also split a single large turn and load tool output on demand.
class TurnStart(NamedTuple):
    offset: int
    line: int
    images: int
    preview: str = ""
    at: float = 0


class TurnHistoryIndex:
    """Keep turn boundaries and a small parsed tail, never the (much larger) command outputs.

    Journal writes append, even a rewind. Image files from withdrawn messages still occupy their original slots.
    Older pages end at the next visible question, so a queued message and its work always travel together.
    """
    LINES = 420
    BYTES = 512 * 1024
    TURNS = 32

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.stamp: os.stat_result | None = None
        self.turns: list[TurnStart] = []
        self.tail: deque[tuple[int, dict[str, Any]]] = deque(maxlen=self.LINES)
        self.lines = self.images = 0

    def _extend(self, stream, stamp: os.stat_result) -> None:
        prev = self.stamp
        if prev and os.path.samestat(prev, stamp):
            if prev.st_size == stamp.st_size and prev.st_mtime_ns == stamp.st_mtime_ns:
                return
            if prev.st_size < stamp.st_size:
                stream.seek(prev.st_size)
        if not stream.tell():
            self.turns.clear()
            self.tail.clear()
            self.lines = self.images = 0
        self.stamp = None
        complete = True
        while (offset := stream.tell()) < stamp.st_size:
            raw = stream.readline(stamp.st_size - offset)
            if not raw:
                return
            if not raw.endswith(b"\n"):
                # A writer can still be finishing a record. Never cache that boundary.
                complete = False
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if ev.get("kind") == "history_trim":
                self.images += ev["skipped"]
            elif ev.get("kind") == "user":
                if not ev.get("queued") and not ev.get("context_only"):
                    preview = display_text(ev)[:240]
                    self.turns.append(TurnStart(offset, self.lines, self.images, preview, ev.get("ts") or 0))
                self.images += int(ev.get("images") or 0)
            elif ev.get("kind") == "rewind":
                del self.turns[max(0, int(ev.get("users") or 0)):]
            self.lines += 1
            self.tail.append((offset, ev))
            while self.tail and stream.tell() - self.tail[0][0] > self.BYTES:
                self.tail.popleft()
        if complete:
            self.stamp = stamp

    def page(self, d: Path, before: str = "", *, sent_only: bool = False) -> dict[str, Any] | None:
        try:
            stream = (d / "log" / "journal.jsonl").open("rb")
        except FileNotFoundError:
            return None if before else {"history": [], "older": None}
        with stream, self.lock:
            stamp = os.fstat(stream.fileno())
            self._extend(stream, stamp)
            end = len(self.turns)
            stop = TurnStart(stamp.st_size, self.lines, self.images)
            if before:
                end = int(before.split(":")[0])
                if not 0 < end < len(self.turns) or before != f"{end}:{self.turns[end].offset}":
                    return None  # the selected turn was rewound, not merely followed by more turns
                stop = self.turns[end]
            first = max(0, end - 1)
            while first > max(0, end - self.TURNS):
                prev = self.turns[first - 1]
                if stop.line - prev.line > self.LINES or stop.offset - prev.offset > self.BYTES:
                    break
                first -= 1
            start = self.turns[first] if first else TurnStart(0, 0, 0)
            previews = [] if before else [{"text": t.preview, "at": t.at} for t in self.turns[:first]]
            if self.tail and start.offset >= self.tail[0][0]:
                records = [ev for pos, ev in self.tail if start.offset <= pos < stop.offset]
            else:
                stream.seek(start.offset)
                records = []
                for raw in stream.read(stop.offset - start.offset).splitlines():
                    try:
                        records.append(json.loads(raw))
                    except ValueError:
                        continue
        older = f"{first}:{start.offset}" if first else None
        if sent_only:
            # The composer needs full messages, including queued ones, but not the work between them.
            inputs = (ev for ev in records if ev.get("kind") in ("user", "rewind"))
            sent = [e.get("display", e)["text"] for e in export.timeline(d, inputs, first) if e["kind"] == "user"]
            return {"sent": sent, "older": older}
        entries = export.timeline(d, records, first, pictures=True, image_start=start.images)
        return {"history": display_events(entries, False, first), "previews": previews, "older": older}


STALE_HISTORY = "This conversation changed. Reopen it to load the current history."
PAGE_TURNS = 3
PAGE_EVENTS = 80
OUTPUT_BYTES = 64 * 1024


# Index journal positions, not the payloads. A segment ends at a turn boundary or a safe point within
# a long turn. Never split a pending tool from its result or an assistant from its interrupt.
INDEX_BYTES = 32 * 1024 * 1024  # maximum persisted position data per journal
SEGMENT_LINES = 128


@dataclass
class HistoryIndex:
    offsets: array = field(default_factory=lambda: array("Q"))
    turns: array = field(default_factory=lambda: array("Q"))
    segments: array = field(default_factory=lambda: array("Q"))
    images: array = field(default_factory=lambda: array("Q"))
    image_count: int = 0
    pending: str | None = None
    complete: bool = True

    def extend(self, f: BinaryIO, end: int) -> None:
        pos = f.tell()
        while pos < end:
            offset = pos
            line = f.readline(end - pos)
            pos += len(line)
            if not line:
                self.complete = False
                return
            self.complete = line.endswith(b"\n")
            try:
                event = json.loads(line.decode())
            except ValueError:
                continue
            kind = event.get("kind")
            if kind == "history_trim":
                self.image_count += event["skipped"]
                continue
            if kind == "rewind":
                n = max(0, int(event.get("users") or 0))
                if n < len(self.turns):
                    cut = self.turns[n]
                    del self.offsets[cut:]
                    del self.turns[n:]
                    segment = bisect_left(self.segments, cut)
                    del self.segments[segment:]
                    del self.images[segment:]
                # Replay the boundary too: it closes an unanswered call before any subsequent result.
                if self.segments:
                    self.offsets.append(offset)
                self.pending = None
                continue
            if kind == "model_call":  # token accounting has no display event
                continue
            at = len(self.offsets)
            start = kind == "user" and not event.get("queued") and not event.get("context_only")
            if start:
                self.turns.append(at)
            # Invisible records (including unmatched results) cannot separate a reply from its cut marker.
            safe = kind in ("user", "assistant", "reasoning", "changes", "turn_end", "transcript_edit", "refusal")
            if kind == "tool_call" and event.get("tool") in (
                    "bash", "switch_worktree", "apply_patch", "view_image", "request_user_input", "finish"):
                safe = True
            if start or not self.segments or (at - self.segments[-1] >= SEGMENT_LINES and not self.pending and safe):
                self.segments.append(at)
                self.images.append(self.image_count)
            if kind == "user":
                self.image_count += int(event.get("images") or 0)
            if kind == "tool_call":
                self.pending = None if event.get("tool") == "finish" else str(event.get("tool"))
            elif kind in ("user", "assistant", "interrupt") or (kind == "tool_result"
                                                                and self.pending == event.get("tool")):
                self.pending = None
            self.offsets.append(offset)

    def question(self, d: Path, n: int) -> dict[str, Any]:
        if not 0 <= n < len(self.turns):
            return {}
        return self.read(d, bisect_left(self.segments, self.turns[n]))[0]

    def records(self, f: BinaryIO, segment: int) -> Iterator[dict[str, Any]]:
        start = self.segments[segment]
        end = self.segments[segment + 1] if segment + 1 < len(self.segments) else len(self.offsets)
        for i in range(start, end):
            f.seek(self.offsets[i])
            yield json.loads(f.readline())

    def recent_text(self, d: Path) -> list[dict[str, Any]]:
        recent: list[dict[str, Any]] = []
        for segment in reversed(range(len(self.segments))):
            events = self.read(d, segment)
            recent[:0] = [event for event in events if event["type"] in ("user", "assistant")]
            if len(recent) >= 8:
                break
        return recent[-8:]

    def read(self, d: Path, segment: int) -> list[dict[str, Any]]:
        if not 0 <= segment < len(self.segments):
            raise ControlError(STALE_HISTORY)
        asked = bisect_left(self.turns, self.segments[segment])
        with (d / "log" / "journal.jsonl").open("rb") as f:
            entries = export._timeline(d, True, source=self.records(f, segment), image_start=self.images[segment])
            return display_events(entries, True, asked)


def history_index(d: Path) -> HistoryIndex:
    """Own the arrays only for this request; even a live controller need not hold old session indexes."""
    path = d / "log" / "journal.jsonl"
    sidecar = path.with_suffix(".index")
    try:
        f = path.open("rb")
    except FileNotFoundError:
        return HistoryIndex()
    with f:
        stamp = history_store.stamp(os.fstat(f.fileno()))
        saved = history_store.load(sidecar, f, stamp, SEGMENT_LINES, INDEX_BYTES)
        if saved is None:
            start, index = 0, HistoryIndex()
        else:
            start, columns, images, pending = saved
            index = HistoryIndex(*columns, image_count=images, pending=pending)
            if start == stamp[2]:
                return index
        f.seek(start)
        index.extend(f, stamp[2])
        history_store.save(sidecar, f, stamp, SEGMENT_LINES, INDEX_BYTES, index)
        return index


def store_turn_images(d: Path, images: list[bytes]) -> list[str]:
    # The journal, not the last surviving file, owns the image numbers (including holes and rewinds).
    if not images:
        return []
    start = history_index(d).image_count - len(images) + 1
    return [export.store_image(d, data, number=i).name for i, data in enumerate(images, start)]


def event_key(segment: int, i: int, event: dict[str, Any]) -> str:
    digest = hashlib.sha256(json.dumps(event, ensure_ascii=False).encode()).hexdigest()[:20]
    return f"{segment}-{i}-{digest}"


def locate(d: Path, index: HistoryIndex, key: str, loaded: dict) -> tuple[int, int, list[dict[str, Any]]]:
    parts = key.split("-")
    if len(parts) == 3 and all(p.isascii() and p.isdigit() and len(p) <= 10 for p in parts[:2]):
        segment, i = map(int, parts[:2])
        if segment not in loaded:
            loaded[segment] = index.read(d, segment)
        events = loaded[segment]
        if i < len(events) and event_key(segment, i, events[i]) == key:
            return segment, i, events
    raise ControlError(STALE_HISTORY)


def turn_segment(index: HistoryIndex, n: int) -> int:
    if not 0 <= n < len(index.turns):
        raise ControlError(STALE_HISTORY)
    return bisect_left(index.segments, index.turns[n])


def turn_previews(d: Path, start: int, count: int) -> dict[str, Any]:
    index = history_index(d)
    turns = []
    # Only read the questions, not their replies, tool arguments or attached images.
    if 0 <= start < len(index.turns):
        with (d / "log" / "journal.jsonl").open("rb") as stream:
            for n in range(start, min(start + min(count, 128), len(index.turns))):
                stream.seek(index.offsets[index.turns[n]])
                ev = json.loads(stream.readline())
                text = display_text(ev)
                turns.append({"n": n, "text": " ".join(text[:240].split())[:150], "at": ev.get("ts")})
    return {"total": len(index.turns), "turns": turns}


def page_event(event: dict[str, Any], segment: int, i: int) -> dict[str, Any]:
    if "_file" not in event:
        return event
    args = event["args"]
    title = str(args.get("description") or "").strip()
    summary = {"description": title[:120]} if title else {"command": str(args.get("command") or "")[:160]}
    shown = {k: v for k, v in event.items() if k != "_file"}
    shown.update(args=summary, detail=event_key(segment, i, event))
    return shown


def history_around(d: Path, n: int, until: int, after: str = "", boundary: str = "") -> dict[str, Any]:
    """Start at the chosen question, paging forward only up to the already mounted live tail."""
    index = history_index(d)
    segment = turn_segment(index, n)
    stop = turn_segment(index, until)
    if segment >= stop:
        raise ControlError("This turn is already visible.")
    # For a sliced last turn its pinned question isn't the start of the mounted events.
    end = (stop, 0)
    if boundary:
        last, offset, _ = locate(d, index, boundary, {})
        if last < stop or (until + 1 < len(index.turns) and last >= turn_segment(index, until + 1)):
            raise ControlError(STALE_HISTORY)
        end = (last, offset)
    i = 0
    if after:
        segment, i, events = locate(d, index, after, {})
    else:
        events = index.read(d, segment)
    before = event_key(segment, i, events[i]) if not after and (segment or i) else None
    result = {"history": [], "before": before, "after": None}
    turns = 0
    while (segment, i) < end:
        for j in range(i, end[1] if segment == end[0] else len(events)):
            event = events[j]
            if len(result["history"]) >= PAGE_EVENTS or ("n" in event and turns >= PAGE_TURNS):
                result["after"] = event_key(segment, j, event)
                return result
            result["history"].append(page_event(event, segment, j))
            turns += "n" in event
        segment += 1
        i = 0
        if (segment, i) < end:
            events = index.read(d, segment)
    return result


def history_page(d: Path, before: str = "") -> dict[str, Any]:
    index = history_index(d)
    segment = len(index.segments) - 1
    page: list[dict[str, Any]] = []
    # A rolling page can start mid-reply, with no turn number and even identical repeated paragraphs.
    # Only recent snapshots need positions for matching their overlap; older pages have a fixed cursor.
    positions = [] if not before else None
    turns = 0
    cursor = None
    while segment >= 0 or before:
        if before:
            segment, end, events = locate(d, index, before, {})
            before = ""
        else:
            events = index.read(d, segment)
            end = len(events)
        for i in range(end - 1, -1, -1):
            event = events[i]
            page.append(page_event(event, segment, i))
            if positions is not None:
                positions.append(f"{segment}:{i}")
            turns += "n" in event
            if len(page) == PAGE_EVENTS or turns == PAGE_TURNS:
                if segment or i:
                    cursor = event_key(segment, i, events[i])
                break
        else:
            segment -= 1
            continue
        break
    page.reverse()
    result = {"history": page, "before": cursor, "total": len(index.turns)}
    if cursor and turns and "n" not in page[0]:
        # Don't split a turn when a shorter page of complete turns is available.
        first = next(i for i, event in enumerate(page) if "n" in event)
        result["history"] = page[first:]
        user = page[first]
        start = turn_segment(index, user["n"])
        result["before"] = event_key(start, 0, user)
    elif cursor and not turns:
        n = bisect_left(index.turns, index.segments[segment] + 1) - 1
        if n >= 0:
            result["asked"] = index.question(d, n)
    if positions:
        result["positions"] = positions[:len(result["history"])][::-1]
    return result


def tool_detail(d: Path, key: str, offset: int) -> dict[str, Any]:
    _, i, events = locate(d, history_index(d), key, {})
    return read_detail(d, events[i], offset)


def find_tools(d: Path, keys: list[str], query: str) -> dict[str, Any]:
    index = history_index(d)
    matches, loaded = {}, {}
    for key in keys:
        _, i, events = locate(d, index, key, loaded)
        data = read_detail(d, events[i], 0, preview=True)
        if query in data["command"].lower() or query in data.get("output", "").lower():
            matches[key] = data
    return matches


def read_detail(d: Path, event: dict[str, Any], offset: int, preview: bool = False) -> dict[str, Any]:
    if "_file" not in event or not 0 <= offset < 2**63:
        raise ControlError("Invalid tool output request.")
    command = str(event["args"].get("command") or "")
    result = {} if offset else {"command": command}
    # Only the journal supplies the filename. A branch may refer to its parent session's outputs.
    try:
        path = Path(str(event["_file"])).resolve()
        relative = path.relative_to(d.parent.resolve())
        if len(relative.parts) != 4 or relative.parts[1:3] != ("log", "outputs") or not path.is_file():
            raise ValueError
        with path.open("rb") as f:
            prefix = f"$ {command}\n".encode()
            if not offset:
                for pos in range(0, len(prefix), OUTPUT_BYTES):
                    block = prefix[pos:pos + OUTPUT_BYTES]
                    if f.read(len(block)) != block:
                        return {**result, "error": "Command output does not match this command."}
            f.seek(len(prefix) + offset)
            raw = f.read(OUTPUT_BYTES + 1)
            # Desktop Find used to see the clipped head and tail. Never scan a multi-GB file to obtain them.
            if preview and len(raw) > OUTPUT_BYTES:
                f.seek(-OUTPUT_BYTES, os.SEEK_END)
                result["tail"] = f.read(OUTPUT_BYTES).decode("utf-8", "replace").rstrip("\n")[-OUTPUT_MAX // 2:]

    except (OSError, ValueError, OverflowError, RuntimeError):
        return {**result, "error": "Command output is missing or unreadable."}
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    more = len(raw) > OUTPUT_BYTES
    text = decoder.decode(raw[:OUTPUT_BYTES], final=not more)
    following = offset + OUTPUT_BYTES - len(decoder.getstate()[0]) if more else None
    if preview and more:
        text = text[:OUTPUT_MAX // 2] + "\n…\n" + result.pop("tail")
    return {**result, "output": text, "next": following}
