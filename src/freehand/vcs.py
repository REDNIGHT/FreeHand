"""Local checkout identity and non-interactive repository discovery."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from freehand.git_executable import WORKTREE_LIST, git_command
from freehand.runtime import osutil


# A repository's own config may specify an executable file monitor, even in an untrusted project.
GIT = ("git", "-c", "core.fsmonitor=false")


class HgError(ValueError):
    pass


def hg_root(cwd: Path) -> Path | None:
    """Only inspect markers. A closer Git worktree takes precedence, even without hg installed."""
    cwd = cwd.resolve()
    for folder in (cwd, *cwd.parents):
        if (folder / '.git').exists():
            break
        if (folder / '.hg').is_dir() and not osutil.is_link(folder / '.hg'):
            return folder
    return None


def hg(root: Path, *args: str, allowed: tuple[int, ...] = (0,), timeout: int = 30) -> str:
    # Reading a status or making a checkpoint must never run a project's hooks or extensions.
    env = dict(os.environ, HGPLAIN='1', HGRCSKIPREPO='1', HGENCODING='utf-8')
    env.pop('HGPLAINEXCEPT', None)
    try:
        result = subprocess.run(['hg', '--noninteractive', *args], cwd=root, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding='utf-8', errors='replace', timeout=timeout)
    except OSError:
        raise HgError('Install hg and check PATH. 请安装 Mercurial 并检查 PATH。') from None
    except subprocess.TimeoutExpired:
        raise HgError('Mercurial timed out. Check the repository and its locks.') from None
    if result.returncode not in allowed:
        raise HgError((result.stderr or result.stdout or 'Mercurial failed.')[-4000:].strip())
    return result.stdout


def workspace(cwd: Path) -> dict[str, str]:
    """Local checkout identity, without inspecting changed files, configuration values or remotes."""
    here = {'cwd': str(cwd)}
    if root := hg_root(cwd):
        here.update(vcs='mercurial', worktree=str(root))
        try:
            template = '{dict(branch,activebookmark,p1rev,p1node)|json}'
            current = json.loads(hg(root, 'log', '-r', 'wdir()', '-T', template, timeout=2))
            here.update(branch=current['branch'], bookmark=current['activebookmark'] or '(none)',
                        revision=f"{current['p1rev']}:{current['p1node'][:12]}")
            if (root / '.hg/sharedpath').exists():
                store = Path(hg(root, 'root', '-T', '{storepath}', timeout=2)).resolve()
                if store.name == 'store' and store.parent.name == '.hg':
                    here['main_worktree'] = str(store.parent.parent)
            else:
                here['main_worktree'] = str(root)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError):
            pass  # A missing executable or unavailable store must not prevent a message.
        return here

    env = {k: v for k, v in os.environ.items() if not k.startswith('GIT_')}

    def git(*args: str) -> str:
        result = subprocess.run(git_command(GIT, *args), cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                                capture_output=True, encoding='utf-8', errors='replace', timeout=2, check=True)
        return result.stdout.rstrip('\n')

    try:
        root = git('rev-parse', '--show-toplevel')
        if not root:
            return here
        here.update(vcs='git', worktree=root)
        # Git lists the primary checkout first, including when invoked in a linked worktree's subdirectory.
        listing = git(*WORKTREE_LIST)
        for index, block in enumerate(listing.split('\0\0')):
            fields = dict(line.partition(' ')[::2] for line in block.split('\0'))
            if not index and 'bare' not in fields and fields.get('worktree'):
                here['main_worktree'] = fields['worktree']
            if fields.get('worktree') == root:
                if 'branch' in fields:
                    here['branch'] = fields['branch'].removeprefix('refs/heads/')
                elif 'detached' in fields:
                    here.update(branch='(detached HEAD)', revision=fields['HEAD'][:12])
                break
    except (OSError, subprocess.SubprocessError, KeyError):
        pass
    return here
