"""A short, opt-in file metadata probe. Never run user Python in the server or an Agent process."""
from __future__ import annotations

import hashlib
import os
import stat
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from freehand.schedule_store import require

MAX_SOURCE = 32768
LIMIT = 10
# Start the interpreter before applying Seatbelt so the policy needs no interpreter, library or user-home reads.
# The program receives only its source, no inherited handles, configuration, project file contents or network.
RUNNER = r'''
import ctypes, datetime, json, os, pathlib, re, resource, sys, time
resource.setrlimit(resource.RLIMIT_CPU, (5, 5))
resource.setrlimit(resource.RLIMIT_FSIZE, (4096, 4096))
resource.setrlimit(resource.RLIMIT_NOFILE, (16, 16))
resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
lib = ctypes.CDLL('/usr/lib/libsandbox.dylib')
error = ctypes.c_char_p()
policy = b'(version 1)(deny default)(allow file-read-metadata (subpath (param "ROOT")))(allow signal (target self))'
params = (ctypes.c_char_p * 3)(b'ROOT', os.getcwdb(), None)
if lib.sandbox_init_with_parameters(policy, 0, params, ctypes.byref(error)) != 0:
    sys.exit(77)
code = sys.stdin.buffer.read()
exec(compile(code, 'check.py', 'exec'), {'__name__': '__main__'})
'''


def digest(source):
    require(isinstance(source, str) and source.strip() and len(source.encode()) <= MAX_SOURCE, '请输入 32 KiB 以内的脚本')
    require(sys.platform == 'darwin', 'Python 检测需要 macOS 沙箱')
    return hashlib.sha256(source.encode()).hexdigest()


def script(directory):
    folder = directory / 'scheduler'
    require(not folder.is_symlink() and folder.resolve() == folder, '无效的脚本目录')
    return folder / 'check.py'


def save(directory, source):
    target = script(directory)
    target.parent.mkdir(mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        tmp.write(source.encode())
        tmp.flush()
        os.fsync(tmp.fileno())
    os.replace(tmp.name, target)


def approved(directory, expected):
    path = script(directory)
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1, '脚本必须是独立文件')
        source = stream.read(MAX_SOURCE + 1).decode()
    require(digest(source) == expected, '脚本已改变，请重新确认')
    return source


def probe(root: Path, source: str, on_start, stopped):
    digest(source)
    python = '/usr/bin/python3' if getattr(sys, 'frozen', False) else sys.executable
    # A bounded regular file (not a pipe) prevents an untrusted print loop from filling RAM or blocking shutdown.
    with tempfile.TemporaryFile() as output:
        with subprocess.Popen([python, '-I', '-S', '-B', '-c', RUNNER], cwd=root, env={'LC_ALL': 'C'},
                              stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL,
                              start_new_session=True) as child:
            try:
                on_start(child.pid)
                deadline = time.monotonic() + LIMIT
                data = source.encode()
                while True:
                    if stopped():
                        return 'stopped'
                    if time.monotonic() >= deadline:
                        return 'check_timeout'
                    try:
                        child.communicate(data, timeout=0.25)
                        break
                    except subprocess.TimeoutExpired:
                        data = None
                if child.returncode:
                    return 'check_error'
                output.seek(0)
                result = output.read(4097).strip()
                return {b'TRIGGER': 'triggered', b'': 'waiting', b'WAIT': 'waiting'}.get(result, 'check_error')
            finally:
                if child.poll() is None:
                    child.kill()
