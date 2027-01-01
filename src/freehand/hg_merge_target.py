"""Follow Hg mainline references without switching either working folder."""
from __future__ import annotations

import json
import re
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from freehand import checkout_guard, conversation_branch, hgflow, hgshares
from freehand.control_events import ControlError
from freehand.merge_target import STALE, MergeBlocked, ai_enabled, confirmed_incoming, handoff, record_merge
from freehand.vcs import HgError, hg, hg_root
from freehand.workbench import WorkbenchError, require


SYNC_MESSAGE = 'Freehand: sync merged changes back to the source branch'


def _ref(path: Path, here: dict) -> dict:
    # Multiple Shares can use the same named branch and even identically named private bookmarks.
    return {'path': str(path), 'branch': here['branch'], 'bookmark': here['bookmark']}


def _check(main: Path, root: Path, records: dict) -> None:
    if root == main:
        require(hg_root(main) == main and hgshares.main_root(main) == main, STALE, 409)
    else:
        hgshares.verified(main, root, records)
        require(not records[str(root)].get('hidden'), STALE, 409)


def resolve(main: Path, name: str) -> dict:
    """Match only live merge destinations; identically named Shares require an explicit path."""
    records = hgshares.registrations(main)
    matches = []
    for path in [str(main), *records]:
        if Path(name).is_absolute() and path != name:
            continue
        dest = Path(path)
        try:
            _check(main, dest, records)
            other = hgflow.current(dest)
        except (WorkbenchError, HgError, OSError):
            continue
        if not other['new_branch'] and other['rev'] >= 0 and name in (path, other['branch'], other['bookmark']):
            matches.append(_ref(dest, other))
    require(len(matches) == 1, 'Choose a unique Hg branch, active bookmark or registered checkout path.')
    return matches[0]


def _check_source(main: Path, root: Path, records: dict, *, writing=False) -> None:
    # Native Shares may be the conversation's source, never an unregistered destination.
    if root != main and str(root) not in records:
        require(hgshares.trusted_native(main, root), 'Choose a trusted Share of this repository.', 409)
    elif writing:
        _check(main, root, records)
    elif root != main:
        # main_root already read this Share's store. Do not start hg again for the same path.
        require(not hgshares.registered(main, root, records).get('hidden'), STALE, 409)


def _source(root: Path):
    main = hgshares.main_root(root)
    records = hgshares.registrations(main)
    _check_source(main, root, records)
    return main, records, hgflow.current(root)


def _logical(path: Path, ref: dict) -> dict:
    kind = 'bookmark' if ref['bookmark'] else 'branch'
    return {'path': str(path), 'kind': kind, 'name': ref[kind]}


def _refs(path: Path, kind: str) -> list[dict]:
    # Mercurial's branch map returns the highest local revision among open heads, not the newest date.
    command, fields = ('bookmarks', 'bookmark,branch') if kind == 'bookmark' else ('branches', 'branch')
    rows = hgflow.refs(path, command, fields=fields)
    return [dict(path=str(path), branch=r['branch'], bookmark=r.get('bookmark', ''), node=r['node']) for r in rows]


def _one(path: Path, logical: dict) -> dict | None:
    # Anchored patterns also return an empty set for deleted names, rather than an Hg abort.
    name = logical['name']
    pattern = json.dumps('re:^' + re.escape(name) + '$', ensure_ascii=False)
    bookmark = logical['kind'] == 'bookmark'
    query = f'bookmark({pattern})' if bookmark else f'max(head() and branch({pattern}) and not closed())'
    row = hg(path, 'log', '-r', query, '-T', '{dict(branch,node)|json}')
    if row:
        return dict(json.loads(row), path=str(path), bookmark=name if bookmark else '')
    return None


def _menu_rows(main: Path) -> list[dict]:
    with ThreadPoolExecutor(max_workers=2) as pool:
        return [r for rows in pool.map(lambda kind: _refs(main, kind), ('branch', 'bookmark')) for r in rows]


def candidates(cwd: Path, expected_main: str = "", *, refresh=False) -> dict:
    root = hg_root(cwd)
    require(root is not None, STALE, 409)
    # A previous summary is only a hint: check the local Share pointer before reusing its main directory.
    main = Path(expected_main)
    if not main.is_absolute() or main == root or not hgshares._points_to(root, main):
        main = hgshares.main_root(root)
    records = hgshares.registrations(main)
    _check_source(main, root, records)
    _check(main, main, records)
    from freehand import branch_snapshot
    snapshot = branch_snapshot.hg(main, refresh)
    refs = [dict(path=str(main), branch=r['branch'], bookmark=r['bookmark'], node=r['node'])
            for rows in snapshot['refs'].values() for r in rows]
    return {'cwd': str(cwd), 'root': str(root), 'mainRoot': str(main), 'refs': refs,
            'worktreeBase': checkout_guard.worktree_base(main, 'hg').as_posix(),
            'refreshed': snapshot['refreshed'], 'fresh': snapshot['fresh']}


def mainline_bookmarks(cwd: Path, *, draft: bool) -> dict:
    """Only the open mainline picker needs bookmarks outside its initial folder."""
    from freehand.checkout_draft import _identity
    root = hg_root(cwd)
    require(root is not None, STALE, 409)
    main = hgshares.main_root(root)
    records = hgshares.registrations(main)
    if draft and root != main and str(root) not in records:
        # A native Share can start a draft with its own refs, not select other directories.
        return {'mainRoot': str(root), 'refs': []}
    _check_source(main, root, records)
    initial = root if draft else main
    paths = [main, *(Path(path) for path, record in records.items() if not record.get('hidden'))]

    def bookmarks(path):
        try:
            _check(main, path, records)
            rows = _refs(path, 'bookmark')
        except (WorkbenchError, HgError, OSError):
            # One unavailable Share must not hide the remaining folders' bookmarks.
            return []
        if not draft:
            return [_ref(path, row) for row in rows]
        identity = _identity(path, 'hg')
        return [dict(row, identity=identity) for row in rows]

    with ThreadPoolExecutor(max_workers=4) as pool:
        groups = pool.map(bookmarks, (path for path in paths if path != initial))
        return {'mainRoot': str(main), 'refs': [row for group in groups for row in group]}


def _saved(main: Path, prefs: dict):
    saved, logical = prefs.get('hg'), prefs.get('hgRef')
    if logical and logical['kind'] == 'branch':
        # Named branches belong to the shared store, not the folder used by the new-chat picker.
        logical = dict(logical, path=str(main))
    elif not logical and saved and saved.get('path') == str(main):
        logical = _logical(main, saved)
    return saved, logical


def _lookup(main: Path, root: Path, records: dict, here: dict, prefs: dict, *, menu: bool):
    _check(main, main, records)
    saved, logical = _saved(main, prefs)
    default = saved is None and not logical
    rows = _menu_rows(main) if menu else []
    if default:
        active = here if root == main else hgflow.current(main)
        if not active['new_branch'] and active['rev'] >= 0:
            logical = _logical(main, active)
    other = next((r for r in rows if _logical(main, r) == logical), None)
    if not menu and logical and logical['path'] == str(main):
        other = _one(main, logical)
    # Only an explicitly bound Share may contribute a private target. Never scan the registry.
    selected = logical or saved
    if selected and selected['path'] != str(main):
        dest = Path(selected['path'])
        try:
            if dest != root:
                _check(main, dest, records)
            if logical:
                other = _one(dest, logical)
            else:
                checkout = here if dest == root else hgflow.current(dest)
                if not checkout['new_branch'] and checkout['rev'] >= 0 and _ref(dest, checkout) == saved:
                    other = dict(saved, node=checkout['node'])
        except (WorkbenchError, HgError, OSError):
            pass
        if other:
            rows.insert(0, other)
    return other, [_ref(Path(r['path']), r) for r in rows] if menu else []


def _save(c, cwd, root, main, records, here, ref=None, *, by_name=False):
    prefs = conversation_branch.merge_prefs(c.dir)
    # A draft may also record the active checkout. It cannot grant permission to a different logical target.
    saved, logical = _saved(main, prefs)
    selected = _logical(Path(ref['path']), ref) if ref else None
    same = logical == selected if logical else saved == ref
    if not ref or not same:
        prefs.pop('aiMerge', None)
        prefs.pop('aiSource', None)
    prefs.pop('hgRef', None)
    prefs['hg'] = {}
    if ref:
        if by_name or ref['path'] == str(main):
            prefs['hgRef'] = selected
        else:
            prefs['hg'] = ref
    state = _state(cwd, root, main, records, here, prefs, menu=True)
    if ref:
        require(state.get('destination') == ref, STALE, 409)
    conversation_branch.save_merge(c.dir, prefs)
    return state


def clear(c, cwd: Path, root: Path, data: dict) -> dict:
    main, records, here = _source(root)
    require(here['branch'] == data.get('branch') and here['bookmark'] == data.get('bookmark'), STALE, 409)
    return _save(c, cwd, root, main, records, here)


def choices(c, cwd: Path, root: Path, *, menu: bool) -> dict:
    main, records, here = _source(root)
    return _state(cwd, root, main, records, here, conversation_branch.merge_prefs(c.dir), menu=menu)


def _only_return_merges(root: Path, node: str, base: str) -> bool:
    # A later pull can build on an earlier return merge that main never needed to receive.
    query = f'only(id("{node}") and merge(), id("{base}"))'
    rows = hg(root, 'log', '-r', query, '-T', '{node} {p2node}\\n').splitlines()
    outgoing = dict(row.split() for row in rows)
    # Every second parent must exist and already belong to main's history.
    if not outgoing or any(parent == '0' * 40 or parent in outgoing for parent in outgoing.values()):
        return False
    return all(not hg(root, 'status', '--rev', parent, '--rev', rev) for rev, parent in outgoing.items())


def _state(cwd: Path, root: Path, main: Path, records: dict, here: dict, prefs: dict, *, menu: bool) -> dict:
    state = {'repo': True, 'vcs': 'hg', 'root': str(root), 'cwd': str(cwd), 'branch': here['branch'],
             'aiMerge': False,
             'bookmark': here['bookmark'], 'sourceId': here['node'], 'target': '', 'merged': None, 'targets': []}
    other, state['targets'] = _lookup(main, root, records, here, prefs, menu=menu)
    state['mainRoot'] = str(main)
    state['noMainline'] = (not other and not prefs.get('hgRef') and not prefs.get('hg')
                           and here['rev'] >= 0 and not here['new_branch'] and not here['merging'])
    if not other or here['rev'] < 0:
        # A pending mainline is a label only. Never use the parent commit as its merge destination.
        ref = prefs.get('hgRef')
        if ref and ref['kind'] == 'branch':
            folder = Path(ref['path'])
            try:
                _check(main, folder, records)
                branch = hgflow.current(folder)
                if branch['new_branch'] and branch['branch'] == ref['name']:
                    state['pendingTarget'] = ref['name']
            except (WorkbenchError, HgError, OSError):
                pass
        return state
    ref = _ref(Path(other['path']), other)
    state['aiMerge'] = ref != _ref(root, here) and ai_enabled(prefs, root, here['branch'], here['bookmark'])
    node, base = here['node'], other['node']
    ahead = behind = 0
    if node != base:
        # One log process supplies both the badge and the menu, without a second history query.
        left, right = f'id("{node}")', f'id("{base}")'
        template = (f"{{revset('only({left}, {right})')|count}} "
                    f"{{revset('only({right}, {left})')|count}}")
        ahead, behind = map(int, hg(root, 'log', '-r', left, '-T', template).split())
    state['ahead'] = ahead
    state['behind'] = behind
    merged, incoming = ahead == 0, behind > 0
    # Across named branches the return merge adds a changeset, but no new source work.
    if not merged and here['branch'] != other['branch']:
        merged = _only_return_merges(root, node, base)
    state['incoming'] = incoming
    state.update(target=ref['branch'], destination=ref, targetId=base, merged=merged)
    return state


def _check_bound_share(main: Path, source: dict, target: dict) -> None:
    # Even identically named active bookmarks are private to their working folders.
    if target['bookmark']:
        return
    base, node = f'id("{target["node"]}")', f'id("{source["node"]}")'
    primary = hgflow.current(main)
    if primary['bookmark'] or primary['branch'] != target['branch']:
        return
    require(not primary['merging'] and not primary['new_branch'],
            '主仓有未完成的合并或分支变更，请先核对主仓。', 409)
    # An independent Share ahead of or divergent from the main checkout is not a stale copy.
    if primary['node'] != target['node']:
        behind = f'{base} and ancestors(id("{primary["node"]}"))'
        if not hg(main, 'log', '-r', behind, '-T', '{node}'):
            return
    # No-op and same-branch fast-forward create no changeset. A merge only adds a branch
    # head if neither parent includes an existing head of the destination branch.
    safe = f'({node} and ancestors({base}))'
    if source['branch'] == target['branch']:
        safe += f' or ({base} and ancestors({node}))'
    safe += f' or (head() and branch({base}) and ({base} or ancestors({node})))'
    require(hg(main, 'log', '-r', safe, '-l', '1', '-T', '{node}'),
            '所选主线落后，合并会新增同名分支头，请先核对主仓和合并目标。', 409)


def _merge_in_temporary_share(main: Path, dest: Path, source: dict, target: dict, checkout: dict) -> str | None:
    # The shared store receives the commit; unrelated working files and active bookmarks stay put.
    with tempfile.TemporaryDirectory(prefix='freehand-mainline-') as folder:
        scratch = Path(folder).resolve() / 'checkout'
        hg(main, '--config', 'extensions.share=', 'share', '-U', '--', str(main), str(scratch))
        require(hgshares.main_root(scratch) == main, STALE, 409)
        hgflow.update(scratch, target['node'], timeout=180)
        staged = hgflow.clean(scratch)
        require(staged['node'] == target['node'] and staged['branch'] == target['branch']
                and not staged['bookmark'], STALE, 409)
        require(target in _refs(dest, 'bookmark' if target['bookmark'] else 'branch'), STALE, 409)
        reason = _integrate(source, staged, scratch)
        if not reason and target['bookmark']:
            result = hgflow.current(scratch)['node']
            require(target in _refs(dest, 'bookmark') and hgflow.current(dest) == checkout, STALE, 409)
            hg(dest, 'bookmark', '--inactive', '--rev', result, '--', target['bookmark'])
        return reason


def _merge(bench, root: Path, dest: Path, data: dict, main: Path, target: dict, diverged: bool) -> str | None:
    incoming = data['action'] == 'merge-from-main'
    check_dest = not incoming and dest != root
    try:
        hgshares.idle(bench, root)
        if check_dest:
            hgshares.idle(bench, dest)
    except (ControlError, WorkbenchError):
        raise MergeBlocked('工作目录正在使用中，请等待任务结束后再合并。') from None
    try:
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(hgflow.clean, dest) if check_dest else None
            source = hgflow.clean(root)
            checkout = pending.result() if pending else source
    except WorkbenchError:
        raise MergeBlocked('工作目录存在未提交修改、未跟踪文件或未完成的合并。') from None
    require(source['node'] == data.get('sourceId') and source['branch'] == data.get('branch')
            and source['bookmark'] == data.get('bookmark'), STALE, 409)
    if incoming:
        return _integrate(target, source, root, back=True)
    exact = _ref(dest, checkout) == data['destination'] and checkout['node'] == target['node']
    if not exact:
        # A private bookmark may be inactive, but never move an active one behind its checkout's back.
        require(not target['bookmark'] or checkout['bookmark'] != target['bookmark'], STALE, 409)
        require(dest == main or target['bookmark'], STALE, 409)
    if diverged:
        reason = _integrate(target, source, root)
        if reason:
            return reason
        hgshares.idle(bench, root)
        integrated = hgflow.clean(root)
        require(_ref(root, integrated) == _ref(root, source)
                and hg(root, 'parents', '-r', integrated['node'], '-T', '{node} ').split()
                == [source['node'], target['node']], STALE, 409)
        source = integrated
        if dest == root:
            checkout = source
        else:
            hgshares.idle(bench, dest)
            require(hgflow.clean(dest) == checkout, STALE, 409)
        if target['bookmark']:
            require(target in _refs(dest, 'bookmark'), STALE, 409)
        elif dest == main:
            # A same-branch merge already advanced the shared named head, but not its checkout.
            head = source['node'] if source['branch'] == target['branch'] else target['node']
            require(dict(target, node=head) in _refs(dest, 'branch'), STALE, 409)
            if not exact and head == source['node']:
                return ''
    if not exact:
        return _merge_in_temporary_share(main, dest, source, target, checkout)
    return _integrate(source, target, dest)


def _integrate(source: dict, target: dict, dest: Path, *, back=False) -> str | None:
    result = hgflow.integrate(dest, source['node'], target['node'], target=target)
    if result['result'] == 'integrated':
        return None  # Already included: no new merge to show in the conversation.
    if result['result'] == 'fast-forward':
        return ''
    # Only commit or abort the merge created by this click, never an unrelated pending operation.
    parents = hg(dest, 'parents', '-T', '{node} ').split()
    require(parents == [target['node'], source['node']], STALE, 409)
    if result['result'] == 'conflict':
        hg(dest, 'merge', '--abort')
        return 'Hg 合并冲突，本次合并已撤销。'
    sync_only = back and result['result'] == 'pending'
    hg(dest, 'commit', '-m', SYNC_MESSAGE if sync_only else f"Merge {source['branch']} into {target['branch']}")
    return ''


def operate(bench, c, root: Path, data: dict) -> dict:
    ref = data.get('destination')
    require(isinstance(ref, dict) and isinstance(ref.get('path'), str), STALE, 409)
    dest = Path(ref['path'])
    require(dest.is_absolute(), STALE, 409)
    with hgshares.writing(root) as (main, records):
        _check_source(main, root, records, writing=True)
        here = hgflow.current(root)
        require(here['branch'] == data.get('branch') and here['bookmark'] == data.get('bookmark'), STALE, 409)
        if data.get('action') == 'select':
            if dest != root:
                _check(main, dest, records)
            # A directory selection tracks its checkout; an explicit bookmark tracks its name even if inactive.
            by_name = bool(ref.get('bookmark'))
            if not by_name and (dest != main or ref == {'path': str(dest)}):
                checkout = here if dest == root else hgflow.current(dest)
                require(not checkout['new_branch'] and checkout['rev'] >= 0, STALE, 409)
                require(ref in ({'path': str(dest)}, _ref(dest, checkout)), STALE, 409)
                ref = _ref(dest, checkout)
            require(all(isinstance(ref.get(k), str) for k in ('branch', 'bookmark')), STALE, 409)
            return _save(c, Path(data['expected_cwd']), root, main, records, here, ref, by_name=by_name)
        incoming = confirmed_incoming(data)
        prefs = conversation_branch.merge_prefs(c.dir)
        state = _state(root, root, main, records, here, prefs, menu=False)
        require(state.get('destination') == ref and data.get('target') == ref['branch']
                and state['targetId'] == data.get('targetId') and here['node'] == data.get('sourceId'), STALE, 409)
        other = dict(ref, node=state['targetId'])
        require(dest != root or here['node'] != other['node'], STALE, 409)
        if (incoming and not state['incoming']) or (not incoming and state['merged']):
            return {'merged': True}
        if incoming or state['incoming']:
            bench.check_checkout_write(root)
        if not incoming:
            bench.check_checkout_write(dest)
        if not incoming and dest != main and dest != root:
            _check_bound_share(main, here, other)
        try:
            reason = _merge(bench, root, dest, data, main, other, state['incoming'])
        except MergeBlocked as exc:
            return {'merged': False, 'reason': str(exc)}
        except (HgError, OSError, WorkbenchError, ControlError) as exc:
            if str(exc) == STALE:
                raise
            return {'merged': False, 'reason': 'Hg 操作失败，请检查合并状态，保留原有分支和活动书签。'}
    if not reason:
        if reason is not None:
            record_merge(c, data, destination=ref)
        return {'merged': True}
    state = {'root': str(root), 'branch': _ref(root, here), 'target': ref}
    if incoming:
        state = {'root': str(dest), 'branch': ref, 'target': _ref(root, here)}
    delivery = handoff(c, state, root if incoming else dest, reason, incoming=incoming)
    return {'merged': False, 'reason': reason, **delivery}
