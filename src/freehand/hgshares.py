"""Freehand's local Hg Share registry, keyed by the actual Mercurial store, not by branch name."""
from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import unicodedata
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from subprocess import DEVNULL, CalledProcessError
from subprocess import run as run_trash

from freehand import checkout_guard, hgflow, session
from freehand.runtime import auth, osutil
from freehand.vcs import HgError, hg, hg_root
from freehand.workbench import Workbench, WorkbenchError, all_records, locked, read_json, require


_locks: dict[Path, threading.Lock] = {}


def _same_metadata(path: Path, expected: Path) -> bool:
    if path == expected:
        return True
    # Only stat plausible spelling variants, never arbitrary destinations from a neighbour's pointer.
    if unicodedata.normalize('NFC', str(path)).casefold() != unicodedata.normalize('NFC', str(expected)).casefold():
        return False
    with contextlib.suppress(OSError, ValueError):
        return not osutil.is_link(path) and path.samefile(expected)
    return False


def main_root(root: Path) -> Path:
    if not (root / '.hg/sharedpath').exists():
        return root
    store = Path(hg(root, 'root', '-T', '{storepath}')).resolve()
    require(store.name == 'store' and store.parent.name == '.hg', 'Unsupported Mercurial store.')
    main = store.parent.parent
    # Hg preserves the source spelling supplied at share time, even on case-insensitive filesystems.
    projects = session.load_settings().get('projects')
    if isinstance(projects, dict) and str(main) not in projects:
        for name in projects:
            if _same_metadata(Path(name) / '.hg', store.parent):
                return Path(name)
    return main


def registry(main: Path) -> Path:
    key = hashlib.sha256(os.fsencode(main)).hexdigest()
    return auth.home() / 'hg-shares' / f'{key}.json'


def read_records(path: Path, valid) -> dict:
    # Unlike discovery hints and display snapshots, these files cannot be rebuilt from the repository.
    error = f'Cannot read file: {path}'
    try:
        records = json.loads(osutil.read_text(path))
    except FileNotFoundError:
        require(not path.is_symlink(), error, 409)
        return {}
    except (OSError, ValueError):
        raise WorkbenchError(error, 409) from None
    require(isinstance(records, dict), error, 409)
    for key, row in records.items():
        require(isinstance(row, dict) and valid(key, row), error, 409)
    return records


def registrations(main: Path) -> dict:
    def valid(path, row):
        identity = row.get('identity')
        return (Path(path).is_absolute() and isinstance(row.get('managed'), bool)
                and isinstance(row.get('hidden', False), bool) and isinstance(identity, list)
                and len(identity) == 4 and all(type(n) is int for n in identity))

    return read_records(registry(main), valid)


@contextlib.contextmanager
def writing(root: Path, *, blocking: bool = True):
    # This lock covers multi-command decisions across Freehand processes. Hg takes its own native locks.
    main = main_root(root)
    index = registry(main)
    index.parent.mkdir(parents=True, exist_ok=True)
    lock = _locks.setdefault(index, threading.Lock())
    with checkout_guard.exclusive(lock, index.with_suffix('.lock'), blocking=blocking):
        require(root.is_dir() and hg_root(root) == root, 'Mercurial working folder changed.', 409)
        yield main, registrations(main)


def identity(target: Path) -> list[int]:
    result = []
    for p in (target, target / '.hg'):
        info = p.lstat()
        result.extend((info.st_dev, info.st_ino))
    return result


def registered(main: Path, target: Path, records: dict) -> dict:
    record = records.get(str(target))
    require(record and target.is_dir() and target.resolve() == target and hg_root(target) == target
            and identity(target) == record['identity'] and target != main,
            'Share missing, replaced or not registered for this project.', 409)
    return record


def verified(main: Path, target: Path, records: dict) -> dict:
    record = registered(main, target, records)
    require(main_root(target) == main, 'Share missing, replaced or not registered for this project.', 409)
    return record


def _points_to(target: Path, main: Path) -> bool:
    # Only read Hg's small, local markers; do not invoke hg in a newly discovered directory.
    meta = target / '.hg'
    pointer = meta / 'sharedpath'
    requires = meta / 'requires'
    if osutil.is_link(target) or osutil.is_link(meta) or not pointer.is_file() or osutil.is_link(pointer):
        return False
    if not requires.is_file() or osutil.is_link(requires) or (target / '.git').exists() or target.resolve() != target:
        return False
    with requires.open('rb') as stream:
        flags = stream.read(4096).splitlines()
    with pointer.open('rb') as stream:
        raw = stream.read(8192)
    if not raw or len(raw) == 8192:
        return False
    path = Path(os.fsdecode(raw.rstrip(b'\r\n')))
    if b'relshared' in flags and not path.is_absolute():
        path = meta / path
    elif b'shared' not in flags or not path.is_absolute():
        return False
    return _same_metadata(Path(os.path.normpath(path)), main / '.hg')


def trusted_native(main: Path, target: Path) -> bool:
    return session.trust(main) is True and session.trust(target) is True and _points_to(target, main)


def _external_shares(root: Path, main: Path, listed: set[Path], scan: dict | None) -> list[dict]:
    settings = session.load_settings()
    projects = settings.get('projects')
    if not isinstance(projects, dict):
        projects = {}
    trusted = {p for p, decision in projects.items() if decision == 'trusted'}
    if str(root) not in trusted and (main not in listed or str(main) not in trusted):
        require(scan is None, 'Trust the project before searching. 请先信任项目，再查找工作树。', 403)
        return []
    # Remember hints separately from the management registry. Recheck every pointer even after a restart.
    hints = registry(main).with_suffix('.discovered.json')
    known = set(read_json(hints)) if str(main) in trusted else set()
    if scan is not None:
        known.update(projects)
        web = settings.get('web_projects')
        added = web.get('added') if isinstance(web, dict) else None
        if isinstance(added, list):
            known.update(p for p in added if isinstance(p, str))
    found = set()
    for name in known:
        path = Path(name)
        if not path.is_absolute() or path == main or path in listed:
            continue
        with contextlib.suppress(OSError, RuntimeError, ValueError):
            if _points_to(path, main):
                found.add(path)
    if scan is not None:
        _scan_neighbours(root, main, listed, found, projects, scan)
        if str(main) in trusted:
            saved = {str(path): True for path in sorted(found)}
            # The current external Share is already listed; keep it available when switching back to main.
            if root != main and main not in listed and _points_to(root, main):
                saved[str(root)] = True
            session._atomic_write_json(hints, saved)
    return [{'path': str(path), 'main': False, 'managed': False, 'unregistered': True,
             'selectable': str(path) in trusted and str(main) in trusted,
             'needsTrust': str(main) in trusted and projects.get(str(path)) is None,
             'canRegister': root == main and projects.get(str(path)) in ('trusted', 'untrusted')}
            for path in sorted(found)]


def _scan_neighbours(root: Path, main: Path, listed: set[Path], found: set[Path], projects: dict, scan: dict) -> None:
    folders = {auth.home().resolve() / 'worktrees/hg'}
    # A Share opened separately may be the only hint to a group located far from the main folder.
    parents = set()
    for base in listed | found | {main}:
        if projects.get(str(base)) != 'trusted':
            continue
        if base.parent != base.parent.parent:
            folders.add(base.parent)
            if base in (root, main):
                parents.add(base.parent)
            if base == main:
                # Common layouts put the group next to, rather than inside, the source repository.
                for name in ('worktrees', '.worktrees', f'{base.name}-worktrees', f'{base.name}.worktrees'):
                    folders.add(base.parent / name)
        if base in (root, main):
            folders.update((base / '.worktrees', base / 'worktrees'))
    groups = set()
    other = set()
    scan.update(parents=sorted(map(str, parents)), skipped=0, limited=False)

    def inspect(folder: Path, budget: int | None = None) -> int:
        checked = 0
        try:
            if folder.resolve() != folder:
                return 0
            with os.scandir(folder) as entries:
                for entry in entries:
                    if budget is not None and checked >= budget:
                        scan['limited'] = True
                        break
                    checked += 1
                    try:
                        if not entry.is_dir(follow_symlinks=False):
                            continue
                        path = Path(entry.path)
                        if path == main or path in listed or path in found:
                            continue
                        if _points_to(path, main):
                            found.add(path)
                        elif (path / '.hg').is_dir():
                            other.add(path)
                        elif (folder in parents and path not in folders and not entry.name.startswith('.')
                              and not (path / '.git').exists() and projects.get(str(path)) != 'untrusted'):
                            groups.add(path)
                    except (OSError, RuntimeError):
                        scan['skipped'] += 1
        except FileNotFoundError:
            pass  # Optional worktrees folders usually do not exist.
        except (OSError, RuntimeError):
            scan['skipped'] += 1
        return checked

    for folder in folders:
        inspect(folder)
    # Never walk recursively or descend into another repository. Bound the extra work on large volumes.
    budget = 4096
    for group in sorted(groups):
        if budget <= 0:
            scan['limited'] = True
            break
        budget -= 1 + inspect(group, budget - 1)
    scan['other'] = len(other)


def locations(root: Path, details: dict | None = None, *, include_saved: bool = False,
              scan: bool = False, panel: bool = False, paths_only: bool = False) -> dict:
    main = main_root(root)
    records = registrations(main)
    if scan and root == main and any(r.get('hidden') for r in records.values()) and session.trust(main) is True:
        # Keep ownership intact across a list-only removal.
        with writing(main) as (_, records):
            for path, record in records.items():
                if record.get('hidden'):
                    with contextlib.suppress(HgError, WorkbenchError, OSError):
                        verified(main, Path(path), records)
                        del record['hidden']
            session._atomic_write_json(registry(main), records)
    registered = root == main or str(root) in records
    if root != main and registered:
        verified(main, root, records)
    trusted_external = not registered and trusted_native(main, root)
    result = {'worktree': root != main, 'worktrees': [], 'can_create': registered or trusted_external}
    rows = result['worktrees']
    if registered:
        result['main'] = str(main)
    elif not (panel or details or include_saved or scan):
        return result
    # A sharedpath alone is not permission to inspect the source working copy or its registry.
    sources = [(str(main), {}), *records.items()] if registered else [(str(root), {})]
    if trusted_external:
        # A trusted native Share can create siblings, without making it a managed checkout itself.
        sources.extend((path, r) for path, r in records.items() if r.get('managed'))

    def describe(entry):
        path, record = entry
        target = Path(path)
        row = {'path': path, 'main': target == main, 'managed': bool(record.get('managed'))}
        if not paths_only and (panel or details or scan):
            try:
                if details and target == root:
                    row.update({k: details[k] for k in ('branch', 'bookmark', 'rev', 'node', 'merging', 'new_branch')})
                    row['committed'] = details.get('committed')
                else:
                    if target not in (root, main):
                        verified(main, target, records)
                    row.update(hgflow.current(target))
            except (HgError, WorkbenchError, OSError) as exc:
                row['error'] = str(exc)
        return row

    visible = [(path, r) for path, r in sources if Path(path) == root or not r.get('hidden')]
    if panel and len(visible) > 1:
        # Keep the original order for tied commit times. Each Share is verified before reading its state.
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows.extend(pool.map(describe, visible))
    else:
        rows.extend(map(describe, visible))
    if panel:
        current = next(w for w in rows if w['path'] == str(root))
        result.update({k: v for k, v in current.items() if k not in ('path', 'managed', 'main')})
    if panel or details or include_saved or scan:
        report = result.setdefault('scan', {}) if scan else None
        found = _external_shares(root, main, {Path(w['path']) for w in rows if not w.get('error')}, report)
        if not registered:
            rows.append({'path': str(main), 'main': True, 'managed': False, 'unregistered': True,
                         'selectable': session.trust(root) is True and session.trust(main) is True})
        rows.extend(w for w in found if not registered or w['path'] not in records)
        # Discovery alone does not authorize running Mercurial in a neighbouring checkout.
        if not paths_only and (panel or details or scan):
            for row in rows:
                if row.get('unregistered') and row.get('selectable'):
                    try:
                        target = Path(row['path'])
                        row.update(hgflow.current(target))
                    except HgError as exc:
                        row['error'] = str(exc)
    return result


def working_branches(main: Path, records: dict) -> set[str]:
    # Before the first commit a branch exists only in the working copy. Read its small local
    # marker rather than starting a Mercurial process for every Share on the new-chat page.
    paths = {main, *map(Path, records)}
    for share in _external_shares(main, main, paths, None):
        if share['selectable']:
            paths.add(Path(share['path']))
    names = set()
    for path in paths:
        with contextlib.suppress(OSError, ValueError):
            if str(path) in records:
                registered(main, path, records)
            if path != main and not _points_to(path, main):
                continue
            marker = path / '.hg/branch'
            if marker.is_file() and not osutil.is_link(marker):
                names.add(marker.read_text(encoding='utf-8').rstrip('\n'))
    return names


def create(root: Path, main: Path, records: dict, data: dict, *, prefer_name: bool = False,
           directory: str | None = None) -> Path:
    if directory is not None and not prefer_name:
        require(checkout_guard.valid_directory(directory), 'Choose a single directory name. 请输入单层目录名。')
    if root != main:
        _selectable(main, root, records)
    mode = data.get('mode', 'bookmark')
    require(mode in ('bookmark', 'folder', 'branch'), 'Choose a Share mode.')
    name = data.get('branch') or 'freehand-' + uuid.uuid4().hex[:8]
    if mode != 'folder':
        hgflow.check_name(root, name)
    elif not prefer_name:
        name = 'freehand'
    extra = data.get('alsoBookmark')
    if extra:
        require(mode == 'branch' and extra != name, 'Choose distinct names for the branch and bookmark.')
        hgflow.check_name(root, extra)
    base = data.get('base') or '.'
    require(base != '0' * 40, 'Make a first commit before creating a Share. 请先完成首次提交。')
    node, _ = hgflow.revision(root, base)
    parent = checkout_guard.worktree_base(main, 'hg')
    require(parent.resolve() == parent and not parent.is_relative_to(main), 'Choose a separate Freehand home.')
    parent.mkdir(parents=True, exist_ok=True)
    # Publish only a complete checkout. Never clean up an existing or already published working folder.
    with tempfile.TemporaryDirectory(dir=parent) as staging:
        checkout = Path(staging) / 'checkout'
        leaf = directory or name.replace('/', '-')
        target = checkout_guard.worktree_target(parent, directory) if directory else parent / leaf
        if directory:
            require(not os.path.lexists(target) and str(target) not in records, 'Share directory exists. 目录已存在。', 409)
        elif not prefer_name or os.path.lexists(target) or str(target) in records:
            target = parent / (leaf[:48] + '-' + uuid.uuid4().hex[:10])
        # Do not use -B: a Share's bookmarks must never move those of another working copy.
        hg(root, '--config', 'extensions.share=', 'share', '-U', '--', str(main), str(checkout))
        require(main_root(checkout) == main, 'Mercurial did not create a Share of this repository.')
        hgflow.update(checkout, node, timeout=180)
        if mode != 'folder':
            hg(checkout, mode, '--', name)
        if extra:
            hg(checkout, 'bookmark', '--', extra)
        require(not os.path.lexists(target), 'That working folder already exists.', 409)
        checkout.rename(target)
    records[str(target)] = {'managed': True, 'identity': identity(target)}
    session._atomic_write_json(registry(main), records)
    return target


def _selectable(main: Path, target: Path, records: dict) -> dict:
    # Choosing a trusted native Share grants neither registry membership nor management rights.
    # Never fall back to discovery for a replaced, previously registered working directory.
    if str(target) in records:
        return verified(main, target, records)
    require(target.is_absolute() and target.resolve() == target and trusted_native(main, target)
            and main_root(target) == main,
            'Choose a trusted Share of this repository.', 409)
    return {'managed': False}


def bind(cwd: Path, data: dict, *, metadata: dict | None = None, prefer_name: bool = False,
         prepare=None, directory: str | None = None, connection: dict | None = None,
         overrides: dict | None = None, config: dict | None = None) -> Path:
    root = hg_root(cwd)
    require(root and data.get('vcs') == 'hg', 'Select a Mercurial project.')
    with writing(root) as (main, records):
        if 'path' in data:
            if root != main:
                _selectable(main, root, records)
            target = Path(str(data['path']))
            external = target != main and not _selectable(main, target, records)['managed']
            here = prepare(target) if prepare else hgflow.current(target)
        else:
            target = create(root, main, records, data, prefer_name=prefer_name, directory=directory)
            external = False
            here = hgflow.current(target)
        info = {'project': main, 'branch': here['bookmark'] or here['branch'], 'base': here['node'], 'vcs': 'hg'}
        info['external'] = external
        return session.create(target, interactive=True, worktree=info, web=True, metadata=metadata,
                              hg_branch=here['branch'], connection=connection, overrides=overrides, config=config)


def switch(move, cwd: Path, root: Path, data: dict) -> dict:
    target = Path(str(data.get('path') or ''))
    with writing(root) as (main, records):
        require(target != root and target.is_absolute() and target.resolve() == target,
                'Choose another registered working folder.', 409)
        for folder in (root, target):
            if folder == main:
                require(hg_root(main) == main and main_root(main) == main, 'The source repository changed.', 409)
                continue
            record = _selectable(main, folder, records)
            # An existing conversation keeps its project instructions when it moves.
            level = session.trust(folder)
            if not record['managed'] or level is not None:
                require(level is not None and level == session.trust(main),
                        'Use a new conversation for working folders with different trust decisions.', 403)
        here = hgflow.current(target)
        return move(cwd, target, here['bookmark'] or here['branch'])


def idle(bench: Workbench, target: Path, removing: bool = False, *, exclude: str | None = None) -> None:
    def within(path) -> bool:
        return bool(path and Path(path).resolve().is_relative_to(target))

    for terminal in list(bench.terminals.values()):
        require(not (within(terminal.cwd) and terminal.process.poll() is None), 'Close terminals in this Share.', 409)
    for controller in list(bench.hub.controllers.values()):
        if within(controller.agent.cfg.get('workdir') or controller.cwd):
            controller.idle()
    for record in all_records():
        if record['id'] == exclude:
            continue
        if within(record.get('cwd')) or within(read_json(record['path'] / 'config.json').get('workdir')):
            require(not removing, 'Move active conversations to Trash before removing their Share.', 409)
            require(not locked(record['path']), 'A conversation in this folder is running.', 409)


def merge(bench: Workbench, main: Path, target: Path, data: dict) -> dict:
    node = data.get('commit')
    require(data.get('confirm') is True and isinstance(node, str) and re.fullmatch('[0-9a-f]{40}', node),
            'Confirm the full changeset ID to merge.')
    idle(bench, main)
    idle(bench, target)
    require(hgflow.clean(target)['node'] == node, 'The Share has moved. Review its new revision.', 409)
    destination = hgflow.clean(main)
    return hgflow.integrate(main, node, destination['node'], target=destination)


def _removal_target(main: Path, target: Path, records: dict, *, managed: bool) -> None:
    record = records.get(str(target), {})
    if record.get('managed') and target.parent.is_relative_to(checkout_guard.worktree_base(main, 'hg')):
        verified(main, target, records)
        return
    require(not managed, 'Only Freehand-created Shares can be removed.')
    require(target != main and trusted_native(main, target) and main_root(target) == main,
            'Verify the shared repository and trust both the main folder and the Hg Share.', 409)
    if str(target) in records:
        registered(main, target, records)


def check_removal(bench: Workbench, main: Path, target: Path, records: dict, *, managed: bool,
                  exclude: str | None = None) -> dict:
    _removal_target(main, target, records, managed=managed)
    idle(bench, target, removing=True, exclude=exclude)
    here = hgflow.clean(target)
    require(not hg(target, 'shelve', '--list', '--quiet'), 'Restore or move the shelves first.', 409)
    for directory, dirs, _ in os.walk(target):
        if Path(directory) == target:
            dirs.remove('.hg')
        require(not {'.git', '.hg'}.intersection(dirs), 'Nested repositories must be moved first.', 409)
    require(not any(os.path.lexists(p) for p in (target / '.hg/wlock', main / '.hg/store/lock')),
            'Mercurial is busy.', 409)
    return here


def remove(bench: Workbench, main: Path, target: Path, records: dict) -> dict:
    with checkout_guard.binding(target):
        expected = identity(target)
        check_removal(bench, main, target, records, managed=False)
        return retire(bench, main, target, records, expected=expected, managed=False)


def _system_trash(target: Path) -> None:
    if sys.platform == 'win32':
        from freehand.hg_trash_windows import recycle
        recycle(target)
    elif sys.platform == 'darwin':
        run_trash(['/usr/bin/trash', '-s', str(target)], stdin=DEVNULL, capture_output=True, check=True)
    elif sys.platform == 'linux':
        run_trash(['gio', 'trash', '--', str(target)], stdin=DEVNULL, capture_output=True, check=True)
    else:
        raise OSError('System Trash unavailable')


def retire(bench: Workbench, main: Path, target: Path, records: dict, *, expected: list[int], managed: bool,
           exclude: str | None = None) -> dict:
    idle(bench, target, removing=True, exclude=exclude)
    _removal_target(main, target, records, managed=managed)
    require(identity(target) == expected, 'The Hg Share changed. Refresh and try again.', 409)
    try:
        _system_trash(target)
    except (OSError, CalledProcessError) as exc:
        message = 'Could not move the Hg Share to the system Trash.'
        if isinstance(exc, FileNotFoundError):
            if sys.platform == 'darwin':
                message = 'Moving an Hg Share to the system Trash requires macOS 15 or later.'
            elif sys.platform == 'linux':
                message = 'Moving an Hg Share to the system Trash requires gio.'
        raise WorkbenchError(message, 409) from None
    require(not os.path.lexists(target), 'Could not move the Hg Share to the system Trash.', 409)
    if records.pop(str(target), None) is not None:
        session._atomic_write_json(registry(main), records)
    _forget_saved(main, target, required=False)
    return {'trashed': True}


def _forget_saved(main: Path, target: Path, *, required: bool) -> None:
    hints = registry(main).with_suffix('.discovered.json')
    saved = read_json(hints)
    if str(target) not in saved:
        require(not required, 'This Share is no longer listed. Refresh the panel.', 409)
        return
    del saved[str(target)]
    session._atomic_write_json(hints, saved)


def operate(bench: Workbench, root: Path, data: dict) -> dict:
    action = data.get('action')
    with writing(root) as (main, records):
        if action == 'worktree-add':
            return {'share': str(create(root, main, records, data, directory=data.get('directory')))}
        if action in ('worktree-register', 'worktree-remove', 'worktree-forget', 'worktree-dismiss',
                      'worktree-hide', 'merge-back'):
            require(root == main, 'Manage Shares from the main working folder.')
            target = Path(str(data.get('path') or ''))
            require(target.is_absolute() and target != main, 'Choose another working folder.')
            if action == 'worktree-dismiss':
                require(data.get('confirm') is True and session.trust(main) is True and str(target) not in records,
                        'Confirm removal of a discovered Share from the list.')
                _forget_saved(main, target, required=True)
                return {'ok': True}
            if action == 'worktree-register':
                require(session.trust(target) is not None and target.resolve() == target and hg_root(target) == target,
                        'Open the external Share as a project and decide whether to trust it first.', 403)
                require(str(target) not in records and main_root(target) == main, 'Choose a new Share of this project.')
                records[str(target)] = {'managed': False, 'identity': identity(target)}
            elif action == 'worktree-hide':
                record = records.get(str(target))
                require(data.get('confirm') is True and record and record.get('managed'),
                        'Confirm hiding this Freehand-created Share.')
                record['hidden'] = True
            elif action == 'merge-back':
                verified(main, target, records)
                return merge(bench, main, target, data)
            else:
                require(data.get('confirm') is True, 'Confirm the selected Share.')
                if action == 'worktree-remove':
                    return remove(bench, main, target, records)
                require(str(target) in records and not records[str(target)]['managed'],
                        'Only external Shares can be unregistered.')
                _forget_saved(main, target, required=False)
                del records[str(target)]
            session._atomic_write_json(registry(main), records)
            return {'ok': True}
        idle(bench, root)
        if action in ('remote-select', 'remote-edit'):
            from freehand import remote_choices
            return remote_choices.configure(root, data, main=main)
        if action in ('push', 'pull', 'incoming', 'outgoing'):
            from freehand import hgremote
            return hgremote.operate(hgremote.remote_root(root, main), data)
        if data.get('mainPaths') and action in ('remote-add', 'remote-remove'):
            from freehand import hgremote
            return hgremote.operate(main, data)
        record = records.get(str(root), {})
        if record.get('managed') and action in ('switch', 'commit', 'branch-create', 'branch-close', 'merge-ref'):
            verified(main, root, records)
        return hgflow.operate(root, data)
