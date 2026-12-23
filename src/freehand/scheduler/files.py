"""Only regular project files cross the sandbox boundary. Never follow links in either direction."""
from __future__ import annotations

import contextlib
import hashlib
import os
import stat
import uuid
from pathlib import Path

from freehand import workbench

LIMIT = 512 * 1024


def visible(name):
    return not (name.startswith('.') or ':' in name or any(ord(c) < 32 for c in name)
                or name.casefold() in ('auth.json', 'credentials', 'id_rsa', 'id_ed25519', 'id_ecdsa', 'id_dsa')
                or name.casefold().endswith(('.pem', '.key', '.p12', '.pfx', '.env', '.keychain-db')))


class Files:
    def __init__(self, root: Path, writable: bool):
        self.root = root.resolve(strict=True)
        self.writable = writable
        self.seen = {}

    @contextlib.contextmanager
    def parent(self, raw):
        path = (self.root / raw).relative_to(self.root)
        if not path.parts or not all(map(visible, path.parts)):
            raise PermissionError
        # Keep the workbench boundary, then pin each directory: a link swapped in after validation cannot redirect I/O.
        workbench.inside(self.root, str(path), exists=False)
        flags = os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW
        fd = os.open(self.root, flags)
        try:
            for name in path.parts[:-1]:
                child = os.open(name, flags, dir_fd=fd)
                os.close(fd)
                fd = child
            yield fd, path.name, path
        finally:
            os.close(fd)

    @staticmethod
    def regular(fd, name):
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > LIMIT:
            raise PermissionError
        source = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        with os.fdopen(source, 'rb') as stream:
            if not os.path.samestat(info, os.fstat(source)):
                raise PermissionError
            data = stream.read(LIMIT + 1)
            if len(data) > LIMIT:
                raise PermissionError
            return data, info.st_mode & 0o777

    def snapshot(self, destination=None):
        # The shell cannot access the source or the manifest. Never copy repository metadata or personal skills.
        total = 0
        result = {}
        for folder, dirs, names, fd in os.fwalk(self.root, follow_symlinks=False):
            base = Path(folder).relative_to(self.root)
            skills = base.parts[:1] in (('.agents',), ('.freehand',))
            if not base.parts:
                dirs[:] = [d for d in dirs if visible(d) or d in ('.agents', '.freehand')]
            elif skills and len(base.parts) == 1:
                dirs[:] = [d for d in dirs if d == 'skills']
                continue
            else:
                dirs[:] = [d for d in dirs if visible(d)]
            if destination:
                (destination / base).mkdir(parents=True, exist_ok=True)
            for name in names:
                if not visible(name):
                    continue
                try:
                    data, mode = self.regular(fd, name)
                except PermissionError:
                    if destination:
                        continue
                    raise
                total += len(data)
                if total > 128 * 1024 * 1024 or len(result) >= 20000:
                    raise PermissionError('Project exceeds snapshot limit')
                path = base / name
                result[path] = hashlib.sha256(data).digest()
                if destination:
                    (destination / path).write_bytes(data)
                    (destination / path).chmod(0o700 if mode & 0o111 else 0o600)
        return result

    def apply(self, copy, before):
        after = copy.snapshot()
        if before.keys() - after.keys():
            raise PermissionError('Deleting project files is not authorized')
        changes = {}
        for path, digest in after.items():
            if before.get(path) == digest:
                continue
            with copy.parent(path) as (fd, name, _):
                data, _ = self.regular(fd, name)
            if b'\x00' in data or hashlib.sha256(data).digest() != digest:
                raise PermissionError
            changes[path] = data.decode()
            with self.parent(path) as (fd, name, _):
                try:
                    current, _ = self.regular(fd, name)
                except FileNotFoundError:
                    current = None
                if current is not None:
                    if b'\x00' in current:
                        raise PermissionError('Not a text file')
                    current.decode()
                value = hashlib.sha256(current).digest() if current is not None else None
                if value != before.get(path) or value != self.seen.get(path):
                    raise PermissionError('File changed')
        for path, text in changes.items():
            self.write(path, text)

    def write(self, raw, text):
        if not self.writable:
            raise PermissionError('Read-only task')
        with self.parent(raw) as (fd, name, path):
            try:
                prior, mode = self.regular(fd, name)
            except FileNotFoundError:
                prior, mode = None, 0o600
            if self.seen.get(path) != (hashlib.sha256(prior).digest() if prior is not None else None):
                raise PermissionError('Read the current file first')
            data = text.encode()
            if len(data) > LIMIT:
                raise PermissionError
            temp = '.schedule-' + uuid.uuid4().hex
            out = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_EXCL, mode, dir_fd=fd)
            try:
                with os.fdopen(out, 'wb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(out)
                if prior is None:
                    os.link(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
                else:
                    if self.regular(fd, name)[0] != prior:
                        raise PermissionError('File changed')
                    os.replace(temp, name, src_dir_fd=fd, dst_dir_fd=fd)
                self.seen[path] = hashlib.sha256(data).digest()
            finally:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(temp, dir_fd=fd)
        return ''
