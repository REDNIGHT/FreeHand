"""Use a capable Git for worktree commands without changing the service's PATH."""
from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
import os
from shutil import which
import subprocess
import sys
import tempfile


WORKTREE_LIST = ('worktree', 'list', '--porcelain', '-z')
MACOS = sys.platform == 'darwin'
SYSTEM_GIT = '/usr/bin/git'
LOCAL_GITS = ('/opt/homebrew/bin/git', '/usr/local/bin/git')


def git_command(prefix: Sequence[str], *args: str) -> list[str]:
    argv = [*prefix, *args]
    if MACOS and argv[0] == 'git' and args[:1] == ('worktree',):
        argv[0] = _worktree_git(os.environ.get('PATH', os.defpath))
    return argv


def _probe(cwd: str, binary: str, *args: str) -> tuple[int, bytes]:
    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1', GIT_CONFIG_GLOBAL=os.devnull, GIT_TERMINAL_PROMPT='0')
    try:
        out = subprocess.run([binary, *args], cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                             capture_output=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return -1, b''
    return out.returncode, out.stdout


@lru_cache(maxsize=8)
def _worktree_git(path: str) -> str:
    # Finder can expose only Apple's Git. Respect custom binaries and never retry a user's worktree operation.
    if which('git', path=path) != SYSTEM_GIT:
        return 'git'
    candidates = [g for g in LOCAL_GITS if os.path.isfile(g) and os.access(g, os.X_OK)]
    if not candidates:
        return 'git'

    # Test the actual framing, independent of the current project's configuration, contents and permissions.
    try:
        with tempfile.TemporaryDirectory() as cwd:
            if _probe(cwd, SYSTEM_GIT, 'init', '--bare', '--template=')[0] != 0:
                return 'git'
            if _probe(cwd, SYSTEM_GIT, *WORKTREE_LIST)[0] == 129:
                for binary in candidates:
                    status, data = _probe(cwd, binary, *WORKTREE_LIST)
                    if status == 0 and data.startswith(b'worktree ') and data.endswith(b'\0\0'):
                        return binary
    except OSError:
        pass  # Preserve Git's own diagnostic if a probe cannot run.
    return 'git'
