"""Local repository discovery and non-interactive Mercurial invocation."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path


class HgError(ValueError):
    pass


def hg_root(cwd: Path) -> Path | None:
    """Only inspect markers. A closer Git worktree takes precedence, even without hg installed."""
    cwd = cwd.resolve()
    for folder in (cwd, *cwd.parents):
        if (folder / '.git').exists():
            break
        if (folder / '.hg').is_dir() and not (folder / '.hg').is_symlink():
            return folder
    return None


def hg(root: Path, *args: str, allowed: tuple[int, ...] = (0,)) -> str:
    # Reading a status or making a checkpoint must never run a project's hooks or extensions.
    env = dict(os.environ, HGPLAIN='1', HGRCSKIPREPO='1', HGENCODING='utf-8')
    env.pop('HGPLAINEXCEPT', None)
    try:
        result = subprocess.run(['hg', '--noninteractive', *args], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding='utf-8', errors='replace', timeout=30)
    except OSError:
        raise HgError('Install hg and check PATH. 请安装 Mercurial 并检查 PATH。') from None
    except subprocess.TimeoutExpired:
        raise HgError('Mercurial timed out. Check the repository and its locks.') from None
    if result.returncode not in allowed:
        raise HgError((result.stderr or result.stdout or 'Mercurial failed.')[-4000:].strip())
    return result.stdout
