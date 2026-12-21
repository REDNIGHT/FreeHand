"""Merge a Share's committed parent into another checkout without switching either working folder."""
from __future__ import annotations

from pathlib import Path

from freehand import hgflow, hgshares, session
from freehand.control_events import ControlError
from freehand.merge_target import FILE, STALE, handoff
from freehand.vcs import HgError, hg, hg_root
from freehand.workbench import WorkbenchError, read_json, require


def _ref(path: Path, here: dict) -> dict:
    # Multiple Shares can use the same named branch and even identically named private bookmarks.
    return {'path': str(path), 'branch': here['branch'], 'bookmark': here['bookmark']}


def _check(main: Path, root: Path, records: dict) -> None:
    if root == main:
        require(hg_root(main) == main and hgshares.main_root(main) == main, STALE, 409)
    else:
        hgshares.verified(main, root, records)
        require(not records[str(root)].get('hidden'), STALE, 409)


def choices(c, cwd: Path, root: Path, *, menu: bool) -> dict:
    main = hgshares.main_root(root)
    records = read_json(hgshares.registry(main))
    _check(main, root, records)
    here = hgflow.current(root)
    saved = read_json(c.dir / FILE).get('hg')
    selected = saved.get('path') if isinstance(saved, dict) else str(main)
    state = {'repo': True, 'vcs': 'hg', 'root': str(root), 'cwd': str(cwd), 'branch': here['branch'],
             'bookmark': here['bookmark'], 'sourceId': here['node'], 'target': '', 'merged': None, 'targets': []}
    for path in [str(main), *records]:
        if path == str(root) or (not menu and path != selected):
            continue
        dest = Path(path)
        try:
            _check(main, dest, records)
            other = hgflow.current(dest)
        except (WorkbenchError, HgError, OSError):
            continue
        if other['rev'] < 0 or other['new_branch']:
            continue
        ref = _ref(dest, other)
        state['targets'].append(ref)
        if path == selected and (not saved or saved == ref) and here['rev'] >= 0:
            node, base = here['node'], other['node']
            included = f'id("{node}") and ancestors(id("{base}"))'
            merged = node == base or bool(hg(root, 'log', '-r', included, '-T', '{node}'))
            state.update(target=ref['branch'], destination=ref, targetId=base, merged=merged)
    return state


def _merge(bench, root: Path, dest: Path, data: dict, main: Path, records: dict) -> str:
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
    result = hgflow.integrate(dest, source['node'], target['node'], target=target)
    if result['result'] in ('integrated', 'fast-forward'):
        return ''
    # Only commit or abort the merge created by this click, never an unrelated pending operation.
    parents = hg(dest, 'parents', '-T', '{node} ').split()
    require(parents == [target['node'], source['node']], STALE, 409)
    if result['result'] == 'conflict':
        hg(dest, 'merge', '--abort')
        return 'Hg 合并冲突，本次合并已撤销。'
    hg(dest, 'commit', '-m', f"Merge {source['branch']} into {target['branch']}")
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
    require(dest.is_absolute() and dest != root, STALE, 409)
    with hgshares.writing(root) as (main, records):
        _check(main, root, records)
        _check(main, dest, records)
        here, other = hgflow.current(root), hgflow.current(dest)
        require(here['branch'] == data.get('branch') and here['bookmark'] == data.get('bookmark')
                and ref == _ref(dest, other) and not other['new_branch'] and other['rev'] >= 0, STALE, 409)
        if data.get('action') == 'select':
            session._atomic_write_json(c.dir / FILE, {'hg': ref})
            return choices(c, Path(data['expected_cwd']), root, menu=False)
        require(data.get('action') == 'merge' and data.get('confirm') is True, 'Confirm the merge.')
        saved = read_json(c.dir / FILE).get('hg')
        require((saved == ref if saved else dest == main) and data.get('target') == ref['branch']
                and here['node'] == data.get('sourceId') and other['node'] == data.get('targetId'), STALE, 409)
        try:
            reason = _merge(bench, root, dest, data, main, records)
        except (HgError, OSError, WorkbenchError) as exc:
            if str(exc) == STALE:
                raise
            reason = 'Hg 操作失败，请检查合并状态，保留原有分支和活动书签。'
    if not reason:
        return {'merged': True}
    state = {'root': str(root), 'branch': _ref(root, here), 'target': ref}
    return {'merged': False, 'reason': reason, **handoff(c, state, dest, reason)}
