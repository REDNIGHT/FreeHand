"""Select Git by command capability without changing the service's PATH."""
from __future__ import annotations

from collections.abc import Sequence
from functools import lru_cache
import os
from shutil import which
import subprocess
import sys
import tempfile


WORKTREE_LIST = ('worktree', 'list', '--porcelain', '-z')
FILTERED_LOG = ('log', '--since-as-filter=@1', '--branches', '--')
SNAPSHOT_ADD = ('add', '-A', '--pathspec-from-file=-', '--pathspec-file-nul')
INITIAL_BRANCH = ('init', '--template=', '--initial-branch=main', 'project')
MAINLINE_FETCH = ('fetch', '--no-tags', '--no-recurse-submodules', '--no-write-fetch-head', '--refmap=')
# An empty wildcard match succeeds even in an unborn bare repository. Never probe against a user's remote.
FETCH_PROBE = (*MAINLINE_FETCH, '--dry-run', '--', '.', 'refs/heads/*:refs/remotes/probe/*')
MERGE_TREE = ('merge-tree', '--write-tree')
MACOS = sys.platform == 'darwin'
SYSTEM_GIT = '/usr/bin/git'
LOCAL_GITS = ('/opt/homebrew/bin/git', '/usr/local/bin/git')


def unsupported_option(option: str) -> str:
    return (f"Git does not support {option}. Upgrade Git or check Freehand's PATH, then restart Freehand. "
            "当前 Git 不支持该参数。请升级 Git 或检查 Freehand 的 PATH，然后重启 Freehand。")


def git_command(prefix: Sequence[str], *args: str) -> list[str]:
    argv = [*prefix, *args]
    if MACOS and argv[0] == 'git':
        path = os.environ.get('PATH', os.defpath)
        if args[:1] == ('worktree',):
            argv[0] = _capable_git(path, WORKTREE_LIST)
        elif args[:1] == ('log',) and any(arg.startswith('--since-as-filter=') for arg in args):
            argv[0] = _capable_git(path, FILTERED_LOG)
        elif args[-len(SNAPSHOT_ADD):] == SNAPSHOT_ADD:
            argv[0] = _capable_git(path, SNAPSHOT_ADD)
        elif args[:1] == ('init',) and any(arg.startswith('--initial-branch=') for arg in args):
            argv[0] = _capable_git(path, INITIAL_BRANCH)
        elif args[:2] == MERGE_TREE:
            argv[0] = _capable_git(path, (*MERGE_TREE, '--stdin'))
        elif args[:len(MAINLINE_FETCH)] == MAINLINE_FETCH:
            argv[0] = _capable_git(path, FETCH_PROBE)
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
def _capable_git(path: str, probe: tuple[str, ...]) -> str:
    # Finder can expose only Apple's Git. Respect custom binaries and never retry a user's operation.
    if which('git', path=path) != SYSTEM_GIT:
        return 'git'
    candidates = [g for g in LOCAL_GITS if os.path.isfile(g) and os.access(g, os.X_OK)]
    if not candidates:
        return 'git'

    # Probe in an empty repository, independent of the current project and its configuration.
    try:
        with tempfile.TemporaryDirectory() as cwd:
            # In a bare repo, add fails before parsing its options.
            init = ('init', '--template=') if probe == SNAPSHOT_ADD else ('init', '--bare', '--template=')
            if _probe(cwd, SYSTEM_GIT, *init)[0] != 0:
                return 'git'
            # Apple Git rejects an unknown log argument with 128, but unsupported command options with 129.
            unsupported = 128 if probe == FILTERED_LOG else 129
            if _probe(cwd, SYSTEM_GIT, *probe)[0] != unsupported:
                return 'git'
            for binary in candidates:
                status, data = _probe(cwd, binary, *probe)
                if status != 0:
                    continue
                if probe != WORKTREE_LIST or (data.startswith(b'worktree ') and data.endswith(b'\0\0')):
                    return binary
    except OSError:
        pass  # Preserve Git's own diagnostic if a probe cannot run.
    return 'git'
