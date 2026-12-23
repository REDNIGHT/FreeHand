"""Merge a Share's committed parent into another checkout without switching either working folder."""
from __future__ import annotations

from pathlib import Path

from freehand import hgflow, hgshares, session
from freehand.control_events import ControlError
from freehand.merge_target import FILE, STALE, handoff
from freehand.vcs import HgError, hg, hg_root
from freehand.workbench import WorkbenchError, read_json, require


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
    records = read_json(hgshares.registry(main))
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
    records = read_json(hgshares.registry(main))
    _check_source(main, root, records)
    return main, records, hgflow.current(root)


def clear(c, cwd: Path, root: Path, data: dict) -> dict:
    main, records, here = _source(root)
    require(here['branch'] == data.get('branch') and here['bookmark'] == data.get('bookmark'), STALE, 409)
    prefs = {**read_json(c.dir / FILE), 'hg': {}}
    session._atomic_write_json(c.dir / FILE, prefs)
    return _state(cwd, root, main, records, here, prefs, None, menu=True)


def choices(c, cwd: Path, root: Path, *, menu: bool) -> dict:
    main, records, here = _source(root)
    prefs = read_json(c.dir / FILE)
    saved = prefs.get('hg')
    selected = saved.get('path') if isinstance(saved, dict) else str(main)
    other = None
    if selected == str(root):
        other = here
    elif isinstance(selected, str) and selected:
        dest = Path(selected)
        try:
            _check(main, dest, records)
            other = hgflow.current(dest)
        except (WorkbenchError, HgError, OSError):
            pass
    return _state(cwd, root, main, records, here, prefs, other, menu=menu)


def _only_return_merges(root: Path, node: str, base: str) -> bool:
    # A later pull can build on an earlier return merge that main never needed to receive.
    query = f'only(id("{node}") and merge(), id("{base}"))'
    rows = hg(root, 'log', '-r', query, '-T', '{node} {p2node}\\n').splitlines()
    outgoing = dict(row.split() for row in rows)
    # Every second parent must exist and already belong to main's history.
    if not outgoing or any(parent == '0' * 40 or parent in outgoing for parent in outgoing.values()):
        return False
    return all(not hg(root, 'status', '--rev', parent, '--rev', rev) for rev, parent in outgoing.items())


def _state(cwd: Path, root: Path, main: Path, records: dict, here: dict, prefs: dict, other, *, menu: bool) -> dict:
    state = {'repo': True, 'vcs': 'hg', 'root': str(root), 'cwd': str(cwd), 'branch': here['branch'],
             'syncBack': prefs.get('syncBack', True),
             'bookmark': here['bookmark'], 'sourceId': here['node'], 'target': '', 'merged': None, 'targets': []}
    # The registry is a list of hints, not authority to merge. Never open unselected working folders here.
    ref = None
    if other and other['rev'] >= 0 and not other['new_branch']:
        saved = prefs.get('hg')
        ref = _ref(Path(saved['path']) if isinstance(saved, dict) else main, other)
    if menu:
        paths = [str(main), *(path for path, row in records.items() if not row.get('hidden'))]
        state['targets'] = [ref if ref and path == ref['path'] else {'path': path}
                            for path in paths if path != str(root)]
        if here['rev'] >= 0 and not here['new_branch']:
            state['targets'].append(_ref(root, here))
    if not ref or here['rev'] < 0 or (prefs.get('hg') and prefs['hg'] != ref):
        return state
    node, base = here['node'], other['node']
    merged = node == base
    incoming = False
    if not merged:
        # One revset answers both directions, including divergent heads (neither is returned).
        query = f'id("{node}") and ancestors(id("{base}"))'
        if menu:
            query = f'({query}) or (id("{base}") and ancestors(id("{node}")))'
        included = hg(root, 'log', '-r', query, '-T', '{node}\\n').splitlines()
        merged = node in included
        incoming = base not in included
    # Across named branches the return merge adds a changeset, but no new source work.
    if not merged and here['branch'] != other['branch']:
        merged = _only_return_merges(root, node, base)
    if menu or ref['path'] == str(root):
        state['incoming'] = incoming
    state.update(target=ref['branch'], destination=ref, targetId=base, merged=merged)
    return state


def _check_mainline(main: Path, dest: Path, source: dict, target: dict) -> None:
    # Even identically named active bookmarks are private to their working folders.
    if target['bookmark']:
        return
    base, node = f'id("{target["node"]}")', f'id("{source["node"]}")'
    if dest != main:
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
    require(hg(dest, 'log', '-r', safe, '-l', '1', '-T', '{node}'),
            '所选主线落后，合并会新增同名分支头，请先核对主仓和合并目标。', 409)


def _merge(bench, root: Path, dest: Path, data: dict, main: Path, records: dict, outcome: dict) -> str:
    try:
        hgshares.idle(bench, root)
        hgshares.idle(bench, dest)
    except (ControlError, WorkbenchError):
        return '工作目录正在使用中，请勿打断其他任务。'
    try:
        source, target = hgflow.clean(root), hgflow.clean(dest)
    except WorkbenchError:
        return '工作目录存在未提交修改、未跟踪文件或未完成的合并。'
    require(source['node'] == data.get('sourceId') and target['node'] == data.get('targetId')
            and source['branch'] == data.get('branch') and source['bookmark'] == data.get('bookmark')
            and _ref(dest, target) == data['destination'], STALE, 409)
    if data['action'] == 'merge-from-main':
        reason = _integrate(main, records, target, source, root, back=True)
        outcome['merged'] = not reason
        return reason
    reason = _integrate(main, records, source, target, dest)
    if reason:
        return reason
    outcome['merged'] = True
    if data.get('syncBack') is not True:
        return ''
    outcome['synced'] = False
    merged = hgflow.current(dest)
    require(_ref(dest, merged) == _ref(dest, target) and not merged['merging'], STALE, 409)
    if merged['node'] != source['node']:
        require(hg(dest, 'parents', '-T', '{node} ', '-r', merged['node']).split()
                == [target['node'], source['node']], STALE, 409)
        hgshares.idle(bench, root)
        require(hgflow.clean(root) == source, STALE, 409)
        reason = _integrate(main, records, merged, source, root, back=True)
        if reason:
            return reason
    outcome['synced'] = True
    return ''


def _integrate(main: Path, records: dict, source: dict, target: dict, dest: Path, *, back=False) -> str:
    result = hgflow.integrate(dest, source['node'], target['node'], target=target)
    if result['result'] in ('integrated', 'fast-forward'):
        return ''
    # Only commit or abort the merge created by this click, never an unrelated pending operation.
    parents = hg(dest, 'parents', '-T', '{node} ').split()
    require(parents == [target['node'], source['node']], STALE, 409)
    if result['result'] == 'conflict':
        hg(dest, 'merge', '--abort')
        return 'Hg 合并冲突，本次合并已撤销。'
    sync_only = back and result['result'] == 'pending'
    hg(dest, 'commit', '-m', SYNC_MESSAGE if sync_only else f"Merge {source['branch']} into {target['branch']}")
    record = records.get(str(dest), {})
    if record.get('managed'):
        node = hgflow.current(dest)['node']
        record.setdefault('commits', []).append(node)
        record['nodes'].extend([target['node'], node])
        session._atomic_write_json(hgshares.registry(main), records)
    return ''


def operate(bench, c, root: Path, data: dict) -> dict:
    ref = data.get('destination')
    require(isinstance(ref, dict) and isinstance(ref.get('path'), str), STALE, 409)
    dest = Path(ref['path'])
    require(dest.is_absolute() and (dest != root or data.get('action') == 'select'), STALE, 409)
    with hgshares.writing(root) as (main, records):
        _check_source(main, root, records, writing=True)
        here = hgflow.current(root)
        if dest == root:
            other = here
        else:
            _check(main, dest, records)
            other = hgflow.current(dest)
        if data.get('action') == 'select' and ref == {'path': str(dest)}:
            ref = _ref(dest, other)
        require(here['branch'] == data.get('branch') and here['bookmark'] == data.get('bookmark')
                and ref == _ref(dest, other) and not other['new_branch'] and other['rev'] >= 0, STALE, 409)
        if data.get('action') == 'select':
            prefs = {**read_json(c.dir / FILE), 'hg': ref}
            session._atomic_write_json(c.dir / FILE, prefs)
            return _state(Path(data['expected_cwd']), root, main, records, here, prefs, other, menu=True)
        incoming = data.get('action') == 'merge-from-main'
        require((incoming or data.get('action') == 'merge') and data.get('confirm') is True, 'Confirm the merge.')
        saved = read_json(c.dir / FILE).get('hg')
        require((saved == ref if saved is not None else dest == main) and data.get('target') == ref['branch']
                and here['node'] == data.get('sourceId') and other['node'] == data.get('targetId'), STALE, 409)
        if dest == main:
            require(not other['merging'], '主仓有未完成的合并，请先核对主仓。', 409)
        if not incoming:
            _check_mainline(main, dest, here, other)
        outcome = {'merged': False}
        try:
            reason = _merge(bench, root, dest, data, main, records, outcome)
        except (HgError, OSError, WorkbenchError, ControlError) as exc:
            if str(exc) == STALE and not outcome['merged']:
                raise
            reason = 'Hg 操作失败，请检查合并状态，保留原有分支和活动书签。'
    if not reason:
        return outcome
    state = {'root': str(root), 'branch': _ref(root, here), 'target': ref}
    if incoming:
        state = {'root': str(dest), 'branch': ref, 'target': _ref(root, here)}
    delivery = handoff(c, state, root if incoming else dest, reason, merged=outcome['merged'], incoming=incoming)
    return {**outcome, 'reason': reason, **delivery}
