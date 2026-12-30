"""Bounded display copies of authorized conversation images, never model input or preview originals."""
from __future__ import annotations

import hashlib
from io import BytesIO
from pathlib import Path
import sys
import tempfile
import threading

from freehand.runtime import osutil
from freehand.runtime.imagefiles import image_mime

# Two simultaneous decodes bound peak memory even when a whole page of screenshots becomes visible.
_decoders = threading.BoundedSemaphore(2)
CACHE_LIMIT = 64


def _resize(data: bytes, size: tuple[int, int]) -> tuple[bytes, str] | None:
    from PIL import Image, ImageOps

    try:
        with Image.open(BytesIO(data), formats=('JPEG', 'PNG', 'WEBP')) as source:
            if source.width * source.height > 40_000_000 or getattr(source, 'is_animated', False):
                return None
            if source.width <= size[0] and source.height <= size[1]:
                return None
            jpeg = source.format == 'JPEG'
            # Ask the JPEG decoder to subsample before allocating a full-size pixel buffer.
            source.thumbnail(size, Image.Resampling.BILINEAR, reducing_gap=1.0)
            ImageOps.exif_transpose(source, in_place=True)
            out = BytesIO()
            if jpeg:
                image = source if source.mode == 'RGB' else source.convert('RGB')
                image.save(out, 'JPEG', quality=86)
                return out.getvalue(), 'image/jpeg'
            source.save(out, 'PNG', compress_level=2)
            return out.getvalue(), 'image/png'
    except (ValueError, OSError, SyntaxError, Image.DecompressionBombError):
        return None


def thumbnail(folder: Path, data: bytes, kind: str, *, attachment: bool = False) -> tuple[bytes, str]:
    # As in attachments.prepare, only the Python 3.11+ distribution includes Pillow.
    if sys.version_info < (3, 11) or kind == 'image/gif':
        return data, kind
    size = (480, 168) if attachment else (800, 400)
    cache = folder / '.state' / 'thumbnails'
    # Paths can be reused after an edit or rewind. Hash only the bytes the original route already authorized.
    path = cache / f'{size[0]}-{hashlib.sha256(data).hexdigest()}.thumb'
    with _decoders:
        try:
            if osutil.is_link(cache.parent) or osutil.is_link(cache) or osutil.is_link(path):
                return data, kind
            if path.is_file():
                small = path.read_bytes()
                mime = image_mime(small)
                if mime in ('image/jpeg', 'image/png'):
                    return small, mime
        except OSError:
            pass
        result = _resize(data, size)
        if result is None:
            return data, kind
        try:
            cache.mkdir(exist_ok=True, mode=0o700)
            tmp = tempfile.NamedTemporaryFile(dir=cache, delete=False)
            try:
                with tmp:
                    tmp.write(result[0])
                osutil.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
            entries = list(cache.glob('*.thumb'))
            if len(entries) > CACHE_LIMIT:
                for old in sorted(entries, key=lambda p: p.stat().st_mtime_ns)[:-CACHE_LIMIT]:
                    old.unlink(missing_ok=True)
        except OSError:
            pass  # Display still works in a read-only session or during a concurrent eviction.
        return result
