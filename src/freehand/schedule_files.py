"""Scheduled commands have no shell. Interpret a small file-only subset, with no subprocess fallback."""
from __future__ import annotations

import contextlib
import hashlib
import os
import re
import shlex
import stat
import uuid
from pathlib import Path

from freehand import workbench

LIMIT = 512 * 1024
DENIED = 'Scheduled tasks only support pwd, ls, cat, head, tail, wc -l, grep and (write mode) echo or cat to a file.'


class Files:
    def __init__(self, root: Path, writable: bool, skill: Path | None = None):
        self.root = root.resolve(strict=True)
        self.writable = writable
        self.skill = skill
        self.seen = {}
        self.changed = False

    @contextlib.contextmanager
    def parent(self, raw, writing=False):
        path = (self.root / raw).relative_to(self.root)
        if (not path.parts or any(p.startswith('.') or ':' in p for p in path.parts)
                or path.name.lower() in ('auth.json', 'credentials', 'id_rsa', 'id_ed25519')
                or path.suffix.lower() in ('.pem', '.key')):
            raise PermissionError
        # Keep the workbench boundary, then pin each directory: a link swapped in after validation cannot redirect I/O.
        workbench.inside(self.root, str(path), exists=not writing)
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
            return stream.read(LIMIT + 1), info.st_mode & 0o777

    def read(self, raw):
        if self.skill and self.root / raw == self.skill:
            # Exactly the selected SKILL.md may live outside the working folder, never its siblings.
            data = Files(self.skill.parent, False).read('SKILL.md')
            return data
        with self.parent(raw) as (fd, name, path):
            data, _ = self.regular(fd, name)
            self.seen[path] = hashlib.sha256(data).digest()
            return data.decode()

    def write(self, raw, text, append):
        if not self.writable:
            raise PermissionError('Read-only task')
        with self.parent(raw, writing=True) as (fd, name, path):
            try:
                prior, mode = self.regular(fd, name)
            except FileNotFoundError:
                prior, mode = None, 0o600
            if prior is not None and self.seen.get(path) != hashlib.sha256(prior).digest():
                raise PermissionError('Read the current file first')
            data = (prior if append and prior else b'') + text.encode()
            if len(data) > LIMIT:
                raise PermissionError
            temp = '.schedule-' + uuid.uuid4().hex
            out = os.open(temp, os.O_CREAT | os.O_WRONLY | os.O_EXCL, mode, dir_fd=fd)
            try:
                with os.fdopen(out, 'wb') as stream:
                    stream.write(data)
                    stream.flush()
                    os.fsync(out)
                self.changed = True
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

    def execute(self, command):
        heredoc = re.fullmatch(r"cat\s*(>>?)\s*([^\s<>]+)\s*<<\s*'?([a-zA-Z_]+)'?\n(.*\n)\3\s*", command, re.S)
        if heredoc:
            return self.write(heredoc[2], heredoc[4], heredoc[1] == '>>')
        lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        lexer.commenters = ''
        args = list(lexer)
        if args == ['pwd']:
            return str(self.root)
        if args and args[0] == 'ls':
            names = [p for p in args[1:] if not re.fullmatch('-[lah]+', p)]
            if not names or names == ['.']:
                entries = os.listdir(self.root)
            elif len(names) == 1:
                with self.parent(names[0]) as (fd, name, _):
                    child = os.open(name, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, dir_fd=fd)
                    try:
                        entries = os.listdir(child)
                    finally:
                        os.close(child)
            else:
                raise PermissionError
            return '\n'.join(sorted(n for n in entries if not n.startswith('.')))
        if len(args) >= 3 and args[0] == 'echo' and args[-2] in ('>', '>>'):
            return self.write(args[-1], ' '.join(args[1:-2]) + '\n', args[-2] == '>>')
        if len(args) == 2 and args[0] == 'cat':
            return self.read(args[1])
        if len(args) in (2, 4) and args[0] in ('head', 'tail'):
            count = int(args[2]) if len(args) == 4 and args[1] == '-n' else 10
            lines = self.read(args[-1]).splitlines()
            return '\n'.join(lines[:count] if args[0] == 'head' else lines[-count:])
        if len(args) == 3 and args[:2] == ['wc', '-l']:
            return str(self.read(args[-1]).count('\n'))
        if len(args) == 3 and args[0] == 'grep':
            return '\n'.join(line for line in self.read(args[2]).splitlines() if args[1] in line)
        raise PermissionError(DENIED)
