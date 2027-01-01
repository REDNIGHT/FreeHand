"""Store the conversation’s chosen branch and merge preferences together, separate from the live checkout."""
from __future__ import annotations

import json
from pathlib import Path

from freehand import conversation_tree, session, vcs
from freehand.control_events import ControlError
from freehand.workbench import WorkbenchError, read_git, read_json, require

FILE = 'worktree.json'
FLOW_CHECKOUT = 'Workflows cannot switch worktrees or branches.'


def current(cwd: Path) -> str | None:
    """None means no repository. Git reports the empty string for a detached HEAD."""
    if root := vcs.hg_root(cwd):
        return vcs.hg(root, 'branch').rstrip('\n')
    if not any((p / '.git').exists() for p in (cwd, *cwd.parents)):
        return None
    return read_git(cwd, 'branch', '--show-current', names=[]).rstrip('\n')


def read(folder: Path, cwd: Path | None = None) -> dict:
    path = folder / FILE
    try:
        saved = json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        if not path.is_symlink():
            return {}
        saved = None
    except (OSError, ValueError):
        saved = None
    if (not isinstance(saved, dict) or not isinstance(saved.get('cwd'), str)
            or not isinstance(saved.get('branch'), str) or not isinstance(saved.get('merge', {}), dict)
            or cwd is not None and saved['cwd'] != str(cwd)):
        raise ControlError(f'Cannot read {FILE} for this folder. 对话分支配置无效或目录不符，未覆盖。')
    return saved


def assigned(folder: Path, cwd: Path) -> str | None:
    return read(folder, cwd).get('branch')


def merge_prefs(folder: Path) -> dict:
    return read(folder).get('merge', {})


def save_merge(folder: Path, prefs: dict) -> None:
    saved = read(folder)
    if not saved:
        raise ControlError(f'Missing {FILE}. 请先确认对话分支。')
    session._atomic_write_json(folder / FILE, {**saved, 'merge': prefs})


def commit_source(state: dict) -> list:
    return [state.get('root'), state.get('branch'), state.get('bookmark') or '']


def save(folder: Path, cwd: Path, branch: str, *, moved_from: Path | None = None,
         selection: dict | None = None) -> None:
    saved = read(folder, moved_from or cwd)
    if saved.get('cwd') != str(cwd) or saved.get('branch') != branch:
        saved.pop('aiCommit', None)
        saved.pop('aiWorktree', None)
    if selection is not None:
        prefs = saved.setdefault('merge', {})
        prefs.update(selection)
        if 'hg' in selection and 'hgRef' not in selection:
            prefs.pop('hgRef', None)
    session._atomic_write_json(folder / FILE, {**saved, 'cwd': str(cwd), 'branch': branch})


def initialize(folder: Path, cwd: Path, *, moved_from: Path | None = None) -> None:
    # Only a verified move can replace the original folder's assignment. A peer may have saved the new one already.
    try:
        previous = assigned(folder, moved_from or cwd)
        if previous is not None and moved_from is None:
            return
        branch = current(cwd)
    except (ControlError, WorkbenchError, vcs.HgError, OSError):
        return  # Opening history remains possible; describe reports an invalid assignment.
    if branch is not None:
        save(folder, cwd, branch, moved_from=moved_from)


def preview(folder: Path, cwd: Path) -> dict | None:
    """Labels only, never evidence of a live checkout or permission to merge."""
    try:
        saved = read(folder, cwd)
    except ControlError:
        return None
    if not saved:
        return None
    root = vcs.hg_root(cwd)
    kind = 'hg' if root else 'git'
    if not root:
        root = next((p for p in (cwd, *cwd.parents) if (p / '.git').exists()), None)
    if not root:
        return None
    labels = {'root': str(root), 'repo': True, 'vcs': kind, 'branch': saved['branch'], 'preview': True}
    prefs = saved.get('merge', {})
    if kind == 'git':
        target = prefs.get('target')
    else:
        ref, dest = prefs.get('hgRef'), prefs.get('hg')
        target = dest.get('branch', '') if isinstance(dest, dict) else None
        if isinstance(ref, dict):
            target = ref.get('name')
            if ref.get('kind') == 'bookmark':
                if isinstance(target, str):
                    labels['targetBookmark'] = target
                target = dest.get('branch') if isinstance(dest, dict) and dest.get('bookmark') == target else None
        elif isinstance(dest, dict) and isinstance(dest.get('bookmark'), str):
            labels['targetBookmark'] = dest['bookmark']
    if isinstance(target, str):
        labels['target'] = target
    return labels


def check_flow(flow: dict, cwd: Path, name: str | None) -> None:
    if str(cwd) != flow['worktree']:
        raise ControlError(f"Worktree mismatch. 工作树不一致：流 {flow['worktree']}，对话 {cwd}。请恢复流绑定的工作树。")
    if name != flow['branch']:
        expected = flow['branch'] or 'Detached HEAD'
        found = '未指定' if name is None else name or 'Detached HEAD'
        raise ControlError(f'Branch mismatch. 分支不一致：流 {expected}，对话 {found}。请恢复流绑定的分支。')


def checkout_permissions(c, saved: dict, source: list) -> tuple[bool, bool]:
    """Return the same commit and worktree permissions for the composer and this turn's instructions."""
    root, branch, _ = source
    if not branch or branch != saved.get('branch'):
        return False, False
    commit = source == saved.get('aiCommit')
    if not c.workflow_stage:
        return commit, source == saved.get('aiWorktree')
    # Continuing a flow may adopt a manual turn. Only a new dispatch has a handoff.
    handoff = c.flow_handoff
    dispatched = (c.workflow_stage == 'running' and handoff is not None
                  and root == str(c.cwd) and not c.agent.cfg.get('read_only'))
    return commit or dispatched, dispatched and handoff.get('aiWorktree') is True


def describe(c, cwd: Path, data: dict) -> dict:
    if not c or not isinstance(data.get('branch'), str) or data.get('error'):
        return data
    try:
        saved = read(c.dir, cwd)
        name = saved.get('branch')
        if name is None:
            # A repository may have been initialized after this conversation was opened.
            with c.lock:
                if c.closed or c.cwd != cwd or read_json(c.dir / 'session.json').get('cwd') != str(cwd):
                    return data
                name = assigned(c.dir, cwd)
                if name is None:
                    name = data['branch']
                    save(c.dir, cwd, name)
        data['assigned_branch'] = name
        if c.workflow_stage:
            check_flow(conversation_tree.task_flow(c.dir.name), cwd, name)
        data['aiCommit'], temporary = checkout_permissions(c, saved, commit_source(data))
        if data.get('root'):
            data['aiWorktree'] = temporary
    except (ControlError, conversation_tree.TreeError) as exc:
        data['branch_error'] = str(exc)
    return data


def check_send(c, *, flow: dict | None = None) -> None:
    cwd = Path(c.agent.cfg.get('workdir') or c.cwd)
    saved = read(c.dir)
    if flow is None and c.workflow_stage:
        try:
            flow = conversation_tree.task_flow(c.dir.name)
        except conversation_tree.TreeError as exc:
            raise ControlError(str(exc)) from exc
    if flow is not None:
        check_flow(flow, cwd, saved.get('branch'))
    if not saved:
        return
    if (saved.get('cwd') != str(cwd) or cwd != c.cwd
            or read_json(c.dir / 'session.json').get('cwd') != str(cwd)):
        raise ControlError('Working folder changed. Reopen this conversation. 工作目录已变化，请重新打开对话。')
    name = saved.get('branch')
    try:
        actual = current(cwd)
    except (WorkbenchError, vcs.HgError, OSError):
        actual = None
    if name != actual:
        expected = name or 'Detached HEAD'
        found = 'unknown' if actual is None else actual or 'Detached HEAD'
        if flow is not None:
            raise ControlError(f'Branch mismatch. 分支不一致：流绑定 {expected}，实际 {found}。请恢复流绑定的分支。')
        raise ControlError(f'Branch mismatch: expected {expected}, current {found}. Select a branch. '
                           f'分支不一致：对话指定 {expected}，实际 {found}。请在输入框下方选择分支后再发送。')


def change(bench, data: dict) -> dict:
    c, cwd = bench.context(data)
    with c.folder_lock, c.lock:
        c._check_open()
        require(not c.workflow_stage, FLOW_CHECKOUT, 409)
        c.idle()
        require(c.cwd == cwd and read_json(c.dir / 'session.json').get('cwd') == str(cwd),
                'The working folder changed. Reopen this conversation.', 409)
        previous = assigned(c.dir, cwd)
        adopt = data['action'] == 'use-current-branch'
        if adopt:
            require(data.get('expected_cwd') == str(cwd) and data.get('assigned_branch') == previous,
                    'The conversation changed. Refresh first. 对话已变化，请刷新。', 409)
            result = {'ok': True}
        else:
            result = bench._post('git', data)
        branch = current(cwd)
        require(branch is not None and (not adopt or branch and branch == data.get('branch')),
                'The branch changed. Refresh first.', 409)
        save(c.dir, cwd, branch)
        return result
