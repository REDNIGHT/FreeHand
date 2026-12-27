"""Disposable desktop journal positions. Never store conversation text or deserialize executable objects."""
from __future__ import annotations

import hashlib
import os
import struct
import sys
import tempfile
from array import array
from pathlib import Path
from typing import BinaryIO, TYPE_CHECKING

if TYPE_CHECKING:
    from freehand.extensions.history import HistoryIndex

# Invalidate old positions when segmentation rules change. Arrays use native byte order.
_MAGIC = b'FHIDX02' + sys.byteorder[:1].encode()
_TOOLS = (None, 'bash', 'switch_worktree', 'apply_patch', 'view_image', 'finish', 'request_user_input')
# Format, segment limit, file identity/size/times, image count, pending tool, array lengths, journal boundary digest.
_HEADER = struct.Struct('<8sIQQQqqQB4Q32s')
_CHECKSUM = 32


def stamp(st: os.stat_result) -> tuple[int, ...]:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def journal_boundary(stream: BinaryIO, size: int) -> bytes:
    # Check both ends of the indexed prefix on append without retaining the last message in the sidecar.
    stream.seek(0)
    digest = hashlib.sha256(stream.read(min(4096, size)))
    if size > 4096:
        stream.seek(max(4096, size - 4096))
        digest.update(stream.read(min(4096, size - 4096)))
    return digest.digest()


def load(path: Path, stream: BinaryIO, current: tuple[int, ...], lines: int, budget: int) -> tuple | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open('rb') as src:
            header = src.read(_HEADER.size)
            magic, limit, dev, ino, size, modified, changed, images, tool, *tail = _HEADER.unpack(header)
            counts, boundary = tail[:-1], tail[-1]
            if magic != _MAGIC or limit != lines or tool >= len(_TOOLS) or (dev, ino) != current[:2]:
                return None
            if size > current[2] or (size == current[2] and (modified, changed) != current[3:]):
                return None
            length = sum(counts) * array('Q').itemsize
            if length > budget or os.fstat(src.fileno()).st_size != _HEADER.size + length + _CHECKSUM:
                return None
            digest = hashlib.sha256(header)
            columns = []
            for count in counts:
                column = array('Q')
                column.fromfile(src, count)
                digest.update(column)
                columns.append(column)
            if src.read(_CHECKSUM) != digest.digest() or boundary != journal_boundary(stream, size):
                return None
            return size, columns, images, _TOOLS[tool]
    except (OSError, EOFError, ValueError, struct.error):
        return None


def save(path: Path, stream: BinaryIO, current: tuple[int, ...], lines: int, budget: int, index: HistoryIndex) -> None:
    columns = index.offsets, index.turns, index.segments, index.images
    if not index.complete or sum(len(a) * a.itemsize for a in columns) > budget or index.pending not in _TOOLS:
        return
    tmp = None
    try:
        header = _HEADER.pack(_MAGIC, lines, *current, index.image_count, _TOOLS.index(index.pending),
                              *(len(a) for a in columns), journal_boundary(stream, current[2]))
        digest = hashlib.sha256(header)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix='.journal-index-', delete=False) as out:
            tmp = Path(out.name)
            out.write(header)
            for column in columns:
                digest.update(column)
                column.tofile(out)
            out.write(digest.digest())
        # Avoid publishing a scan overtaken by an append, trim, or replacement. Concurrent readers see whole files.
        if stamp(os.stat(stream.name)) == current:
            os.replace(tmp, path)
            tmp = None
    except (OSError, struct.error):
        pass  # Read-only or out of space: pagination still works from the journal.
    finally:
        if tmp is not None:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
