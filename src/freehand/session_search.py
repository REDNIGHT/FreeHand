"""A disposable, local projection of journal messages for the web and desktop search boxes."""
from __future__ import annotations

import contextlib
import html
import json
import logging
import os
import re
import sqlite3
import threading
from pathlib import Path
from typing import Any, Callable

from freehand import export
from freehand.extensions.history_store import journal_boundary
from freehand.runtime import auth


Session = dict[str, Any]
Snapshot = tuple[list[Session], dict[str, str]]


def _stamp(path: str) -> tuple[int, ...]:
    try:
        st = os.stat(path)
    except OSError:
        return ()
    return st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _messages(d: Path, offset: int, size: int, boundary: bytes | None = None) -> tuple[list[str], int, bytes | None]:
    """Journal writes append, even a rewind. Never continue from a boundary a writer may still be finishing."""
    events = []
    complete = True
    with (d / "log" / "journal.jsonl").open("rb") as stream:
        # A rewrite in place can grow the journal too. Check the old prefix just as the paging index does.
        if offset and journal_boundary(stream, offset) != boundary:
            offset = 0
        digest = journal_boundary(stream, size)
        stream.seek(offset)
        while (pos := stream.tell()) < size:
            raw = stream.readline(size - pos)
            if not raw:
                raise OSError("Journal changed during search")
            complete = raw.endswith(b"\n")
            if export.journal_kind(raw) not in (None, b"user", b"assistant", b"rewind"):
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("kind") not in ("user", "assistant", "rewind"):
                continue
            if offset and event["kind"] == "rewind":
                # This may retract earlier turns. Replay this journal alone, using the normal rewind boundaries.
                return _messages(d, 0, size)
            events.append(event)
    texts = [e.get("display", e)["text"] for e in export.timeline(d, events) if e["kind"] in ("user", "assistant")]
    return texts, offset, digest if complete else None


def _refresh(db: sqlite3.Connection, found: list[Session], *, prune: bool) -> None:
    db.execute("PRAGMA secure_delete=ON")
    db.execute("BEGIN IMMEDIATE")
    db.execute("CREATE TABLE IF NOT EXISTS journals (sid TEXT PRIMARY KEY, stamp TEXT, boundary BLOB)")
    db.execute("CREATE TABLE IF NOT EXISTS messages (sid TEXT, body TEXT, folded BLOB)")
    db.execute("CREATE INDEX IF NOT EXISTS by_session ON messages(sid)")
    known = {sid: (stamp, digest) for sid, stamp, digest in db.execute("SELECT sid, stamp, boundary FROM journals")}
    for s in found:
        sid, d = s["id"], s["path"]
        stamp = _stamp(str(d / "log" / "journal.jsonl"))
        if not stamp:
            continue
        old, boundary = known.get(sid, (None, None))
        encoded = json.dumps(stamp)
        if old == encoded:
            del known[sid]
            continue
        offset = 0
        if old:
            inode, size, *_ = json.loads(old)
            if inode == stamp[0] and size < stamp[1]:
                offset = size
        try:
            messages, offset, digest = _messages(d, offset, stamp[1], boundary)
        except OSError:
            continue
        known.pop(sid, None)
        if not offset:
            db.execute("DELETE FROM messages WHERE sid=?", (sid,))
        db.executemany("INSERT INTO messages VALUES (?, ?, ?)",
                       ((sid, text, text.lower().encode()) for text in messages))
        db.execute("INSERT OR REPLACE INTO journals VALUES (?, ?, ?)", (sid, encoded if digest else None, digest))
    # Startup preheats only loaded projects. Only a full search can identify removed sessions.
    if not prune:
        return
    for sid in known:
        db.execute("DELETE FROM messages WHERE sid=?", (sid,))
        db.execute("DELETE FROM journals WHERE sid=?", (sid,))


def _quoted(text: str) -> str:
    return "<q>" + html.escape(text, quote=False) + "</q>"


def _excerpt(body: str, needle: str) -> str:
    # Keep quote boundaries across line breaks and snippet cuts. The browser owns the label length.
    parts = re.split(r"<q>([^<]*)</q>", body) if "<q>" in body else [body]
    for i in range(1, len(parts), 2):
        parts[i] = html.unescape(parts[i])
    for i, part in enumerate(parts):
        for line in part.splitlines():
            line = line.strip()
            at = line.lower().find(needle)
            if at < 0:
                continue
            end = at + max(80, len(needle))
            excerpt = ("…" if at > 40 else "") + line[max(0, at - 40):end]
            if i % 2:
                return _quoted(excerpt)
            if i and at <= 40 and part.lstrip().startswith(line):
                excerpt = _quoted(parts[i - 1][:80]) + " " + excerpt
            if i + 1 < len(parts) and end >= len(line) and part.rstrip().endswith(line):
                excerpt += " " + _quoted(parts[i + 1][:80])
            return excerpt
    return ""


def _lines(db: sqlite3.Connection, found: list[Session], needle: str, limit: int) -> dict[str, str]:
    # Literal Unicode substrings, including single characters, punctuation and partial words. No tokenizer needed.
    matches = {}
    keys = [needle.encode()]
    escaped = html.escape(needle, quote=False)
    if escaped != needle:
        keys.append(escaped.encode())
    where = " OR ".join("instr(folded, ?)" for _ in keys)
    query = f"SELECT body FROM messages WHERE sid=? AND ({where}) ORDER BY rowid"
    for s in found:
        # A match in a tag alone is not a visible hit. Try the next matching message in that session.
        for (body,) in db.execute(query, (s["id"], *keys)):
            line = _excerpt(body, needle)
            if line:
                matches[s["id"]] = line
                break
        if len(matches) >= limit:
            break
    return matches


class Index:
    def __init__(self, summaries: Callable[[bool], list[Session]]) -> None:
        self.lock = threading.Lock()
        self.summaries = summaries
        self.path = auth.home() / "search.sqlite3"
        self.worker: threading.Thread | None = None

    def _query(self, path: Path | str, found: list[Session], needle: str, limit: int) -> dict[str, str]:
        with contextlib.closing(sqlite3.connect(path)) as db:
            if isinstance(path, Path):
                path.chmod(0o600)
            with db:
                _refresh(db, found, prune=bool(needle))
            return _lines(db, found, needle, limit) if needle else {}

    def lookup(self, needle: str, limit: int = 40, *, cancelled: Callable[[], bool] = lambda: False) -> Snapshot:
        # One refresh shared by all windows, including requests already in flight during the first build.
        with self.lock:
            if cancelled():
                return [], {}
            found = [s for s in self.summaries(not needle) if s.get("cwd")]
            try:
                lines = self._query(self.path, found, needle, limit)
            except (OSError, sqlite3.DatabaseError) as exc:
                # Do not erase a damaged or busy file. The journals remain the source of truth.
                logging.getLogger(__name__).warning("Search cache unavailable (%s); searching in memory.",
                                                    type(exc).__name__)
                lines = self._query(":memory:", found, needle, limit)
            return found, lines

    def warm(self) -> None:
        if (self.path.parent / "sessions").is_dir():
            self.worker = threading.Thread(target=self.lookup, args=("",), daemon=True)
            self.worker.start()
