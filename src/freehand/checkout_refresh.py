"""Read one visible checkout view. Live invalidations never enter the session journal or replay buffer."""
from __future__ import annotations

import contextlib
import hashlib
import json
import threading
from pathlib import Path

from freehand import vcs


def metadata(cwd: Path, *, shared: bool = False) -> Path | None:
    """Compare Hg pointers as names only. A notification must not grant access to their targets."""
    for root in (cwd, *cwd.parents):
        marker = root / '.git'
        if marker.exists():
            if shared and not marker.is_dir():
                from freehand.workbench import read_git
                common = read_git(cwd, 'rev-parse', '--git-common-dir', names=[], timeout=2).strip()
                return (cwd / common).resolve()
            return marker
        marker = root / '.hg'
        if marker.is_dir() and not marker.is_symlink():
            if shared:
                from freehand import hgshares
                return hgshares.shared_metadata(root) or marker
            return marker
    return None


def repository(cwd: Path) -> str:
    marker = metadata(cwd)
    if not marker:
        return ''
    stat = marker.stat()
    return hashlib.sha256(f'{marker}:{stat.st_dev}:{stat.st_ino}'.encode()).hexdigest()


class CheckoutEvents:
    """Fan out hints to active SSE streams only. No VCS calls or controller locks on the producer thread."""

    def __init__(self):
        self.lock = threading.Lock()
        self.streams = {}

    def watch(self, controller, inbox):
        with self.lock:
            self.streams[inbox] = controller

    def forget(self, inbox):
        with self.lock:
            self.streams.pop(inbox, None)

    def observe(self, source, event):
        kind = event.get('type')
        bash = kind == 'tool_end' and event.get('name') == 'bash'
        if bash or kind in ('shell', 'worktree', 'turn_end', 'idle', 'external'):
            self.changed(source.cwd, source=source, debounce=bash)

    def changed(self, cwd, *, source=None, debounce=False):
        with self.lock:
            for inbox, target in self.streams.items():
                if target is not source:  # Its own live stream already carries the original event.
                    inbox.put({'_checkout': cwd, 'debounce': debounce})

    @staticmethod
    def matches(cwd, other):
        from freehand.workbench import WorkbenchError
        if cwd == other:
            return True
        with contextlib.suppress(OSError, ValueError, WorkbenchError):
            key = metadata(cwd, shared=True)
            return bool(key and key == metadata(other, shared=True))
        return False


def snapshot(cwd: Path, session: bool, query: dict) -> dict:
    """Read header and panel together; never collect another Share's status for a hidden tab."""
    from freehand import gitflow, hgflow, hgshares
    from freehand.workbench import listed_worktrees, read_git, require
    tab = query.get('tab', '') if session else ''
    require(tab in ('', 'Changes', 'History', 'Branches', 'Worktrees', 'Remotes'), 'Unknown checkout tab.')
    require(query.get('cwd') == str(cwd), 'The working folder changed.', 409)
    key = repository(cwd)
    if root := vcs.hg_root(cwd):
        summary = hgflow.summary(root)
        if not summary.get('error'):
            if tab in ('Changes', 'Worktrees'):
                summary['files'] = hgflow.files(root)
            summary.update(hgshares.locations(root, summary if tab == 'Worktrees' else None, include_saved=not session))
            if tab == 'History':
                summary['history'] = json.loads(vcs.hg(root, 'log', '-l', '30', '-Tjson'))
            if tab == 'Branches' or (session and query.get('picker') == '1'):
                summary['refs'] = hgflow.details(root, {'tab': 'refs'})
            if tab == 'Remotes':
                summary.update(hgflow.details(root, {'tab': 'remotes'}))
    else:
        summary = gitflow.summary(cwd, pr=query.get('pr') != '0', changes=tab == 'Changes')
        if summary['repo'] and tab:
            root = Path(summary['root'])
            if tab == 'Worktrees':
                summary['worktrees'] = listed_worktrees(root)
            elif tab == 'History':
                summary['log'] = read_git(root, 'log', '-30', '--format=%h%x09%an%x09%ar%x09%s', names=[]) \
                    if summary['branches'] else ''
                summary['stashes'] = read_git(root, 'stash', 'list', names=[]).splitlines()
    require(repository(cwd) == key, 'The repository changed.', 409)
    return {**summary, 'cwd': str(cwd), 'repository': key}
