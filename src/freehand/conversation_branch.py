"""A conversation's chosen branch is not the repository's live checkout or a merge destination."""
from __future__ import annotations

from pathlib import Path

from freehand import session, vcs
from freehand.workbench import WorkbenchError, read_git, read_json, require

FILE = 'conversation-branch.json'


def current(cwd: Path) -> str | None:
    """None means no repository. Git reports the empty string for a detached HEAD."""
    if root := vcs.hg_root(cwd):
        return vcs.hg(root, 'branch').rstrip('\n')
    if not any((p / '.git').exists() for p in (cwd, *cwd.parents)):
        return None
    return read_git(cwd, 'branch', '--show-current', names=[]).rstrip('\n')


def assigned(folder: Path, cwd: Path) -> str | None:
    saved = read_json(folder / FILE)
    return saved.get('branch') if saved.get('cwd') == str(cwd) else None


def save(folder: Path, cwd: Path, branch: str) -> None:
    session._atomic_write_json(folder / FILE, {'cwd': str(cwd), 'branch': branch})


def initialize(folder: Path, cwd: Path) -> None:
    # Legacy conversations have no assignment. Reopening one must not rewrite its config or history.
    if assigned(folder, cwd) is not None:
        return
    try:
        branch = current(cwd)
    except (WorkbenchError, vcs.HgError, OSError):
        return  # A missing VCS executable should not prevent opening the conversation.
    if branch is not None:
        save(folder, cwd, branch)


def describe(c, cwd: Path, data: dict) -> dict:
    if c and isinstance(data.get('branch'), str) and not data.get('error'):
        name = assigned(c.dir, cwd)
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
    return data


def check_send(c) -> None:
    from freehand.control_events import ControlError
    cwd = Path(c.agent.cfg.get('workdir') or c.cwd)
    saved = read_json(c.dir / FILE)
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
        raise ControlError(f'Branch mismatch: expected {expected}, current {found}. Select a branch. '
                           f'分支不一致：对话指定 {expected}，实际 {found}。请在输入框下方选择分支后再发送。')


def change(bench, data: dict) -> dict:
    c, cwd = bench.context(data)
    with c.folder_lock, c.lock:
        c._check_open()
        c.idle()
        require(c.cwd == cwd and read_json(c.dir / 'session.json').get('cwd') == str(cwd),
                'The working folder changed. Reopen this conversation.', 409)
        adopt = data['action'] == 'use-current-branch'
        if adopt:
            require(data.get('expected_cwd') == str(cwd) and data.get('assigned_branch') == assigned(c.dir, cwd),
                    'The conversation changed. Refresh first. 对话已变化，请刷新。', 409)
            result = {'ok': True}
        else:
            result = bench._post('git', data)
        branch = current(cwd)
        require(branch is not None and (not adopt or branch and branch == data.get('branch')),
                'The branch changed. Refresh first.', 409)
        save(c.dir, cwd, branch)
        return result
