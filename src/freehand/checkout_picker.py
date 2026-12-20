"""Read only the local checkout choices requested by the composer, independently of the visible panel."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from freehand import hgflow, hgshares, vcs, workbench


def choices(cwd: Path, picker: str, *, session: bool, project: bool) -> dict:
    workbench.require(picker in ('trees', 'branches'), 'Choose a worktree or branch menu.')
    if root := vcs.hg_root(cwd):
        result = {'repo': True, 'vcs': 'hg', 'root': str(root), 'cwd': str(cwd)}
        if picker == 'trees' or not session:
            # Existing conversations switch by registered path; only Share creation needs a base revision.
            result.update(hgshares.locations(root, include_saved=True))
            if not session:
                result.update(hgflow.summary(root))
        else:
            # Independent local reads. Do not inspect neighbouring Shares while choosing a branch.
            with ThreadPoolExecutor(max_workers=3) as pool:
                current = pool.submit(hgflow.current, root)
                branches = pool.submit(hgflow.refs, root, 'branches', '--closed', fields='branch,closed')
                bookmarks = pool.submit(hgflow.refs, root, 'bookmarks', fields='bookmark')
                result.update(current.result())
                result['refs'] = {'branches': branches.result(), 'bookmarks': bookmarks.result()}
        return result

    root = workbench.git_root(cwd)
    result = {'repo': True, 'root': str(root), 'cwd': str(cwd)}
    if picker == 'trees' and session:
        rows = workbench.registered_worktrees(cwd) if project else []
        result['worktrees'] = [row for row in rows if row['path'] != str(root)]
        for row in rows:
            if row['path'] == str(root):
                result['branch'] = row['branch']
                break
    elif picker == 'branches':
        refs = workbench.read_git(root, 'for-each-ref', '--sort=-committerdate',
                                  '--format=%(HEAD)%(refname:strip=2)', 'refs/heads', names=[]).splitlines()
        result['branches'] = [ref[1:] for ref in refs]
        result['branch'] = next((ref[1:] for ref in refs if ref.startswith('*')), '')
    # An unborn branch is not in refs/heads, and a detached checkout has no branch at all.
    if not result.get('branch'):
        result['branch'] = workbench.read_git(root, 'branch', '--show-current', names=[]).strip()
    return result
