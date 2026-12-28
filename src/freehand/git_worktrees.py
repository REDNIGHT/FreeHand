"""Creation receipts for linked Git checkouts. A name or location alone never grants removal rights."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path

from freehand import session, workbench
from freehand.runtime import auth
from freehand.workbench import read_git, require


NOT_MANAGED = 'Freehand cannot verify ownership of this worktree.'
BUSY = 'The worktree is locked or a repository operation is in progress.'
DIRTY = 'Commit or move pending changes and untracked files first.'


def receipt(target: Path) -> Path:
    key = hashlib.sha256(os.fsencode(target)).hexdigest()
    return auth.home() / 'git-worktrees' / f'{key}.json'


def _identity(target: Path, main: Path, admin: Path) -> dict:
    identities = []
    for path in (target, target / '.git', main, admin):
        st = path.lstat()
        identities.append([st.st_dev, st.st_ino])
    return {'path': str(target), 'main': str(main), 'admin': str(admin), 'identity': identities}


def register(target: Path) -> None:
    # Git has already created the branch and checkout. A failed receipt must disable cleanup, not strand them
    # by reporting the creation itself as failed.
    try:
        target = target.resolve()
        paths = read_git(target, 'rev-parse', '--absolute-git-dir', '--git-common-dir', names=[])
        admin, common = paths.splitlines()
        record = _identity(target, (target / common).resolve().parent, Path(admin))
        session._atomic_write_json(receipt(target), record)
    except (OSError, ValueError, RuntimeError):
        return


def verified(main: Path, target: Path, *, expected: tuple[str, str] | None = None) -> dict:
    parent = auth.home().resolve() / 'worktrees'
    record = workbench.read_json(receipt(target))
    require(record and target.is_relative_to(parent) and target != parent and target.resolve() == target
            and (target / '.git').is_file() and not (target / '.git').is_symlink()
            and main != target and main.resolve() == main and not main.is_relative_to(target), NOT_MANAGED, 409)
    admin = Path(read_git(target, 'rev-parse', '--absolute-git-dir', names=[]).rstrip('\n'))
    require(record == _identity(target, main, admin) and admin.resolve() == admin
            and workbench.same_repository(main, target), NOT_MANAGED, 409)
    rows = workbench.registered_worktrees(main, details=expected is not None)
    row = next((r for r in rows[1:] if r['path'] == str(target)), None)
    require(row and rows[0]['path'] == str(main), NOT_MANAGED, 409)
    if expected is not None:
        require((row['branch'], row['node']) == expected, 'New Git branch or revision changed.', 409)
    return record


def check_clean(target: Path, record: dict) -> str:
    admin = Path(record['admin'])
    markers = ('locked', 'index.lock', 'HEAD.lock', 'MERGE_HEAD', 'CHERRY_PICK_HEAD', 'REVERT_HEAD',
               'BISECT_START', 'rebase-apply', 'rebase-merge', 'sequencer')
    require(not any(os.path.lexists(admin / name) for name in markers), BUSY, 409)
    # Status alone can omit assume-unchanged and skip-worktree files.
    files = read_git(target, 'ls-files', '-v', '-z', names=[])
    require(not files or (files.endswith('\0') and len(files) < 1_000_000
                          and all(row.startswith('H ') for row in files[:-1].split('\0'))),
            'Not all tracked files can be checked safely.', 409)
    require(not read_git(target, 'status', '--porcelain=v1', '-z', '--untracked-files=all',
                         '--ignore-submodules=none'), DIRTY, 409)
    return read_git(target, 'rev-parse', '--verify', 'HEAD', names=[]).strip()
