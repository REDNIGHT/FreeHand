"""Read only the local checkout choices requested by the composer, independently of the visible panel."""
from __future__ import annotations

from pathlib import Path

from freehand import hgflow, hgshares, vcs, workbench


def choices(cwd: Path, picker: str, *, session: bool, project: bool) -> dict:
    if picker == 'current':
        # A focus check needs neither the list of refs nor a working directory status scan.
        if root := vcs.hg_root(cwd):
            branch = vcs.hg(root, 'branch')
        else:
            branch = workbench.read_git(cwd, 'branch', '--show-current', names=[])
        return {'cwd': str(cwd), 'branch': branch.rstrip('\n')}
    workbench.require(picker in ('trees', 'branches'), 'Choose a worktree or branch menu.')
    if root := vcs.hg_root(cwd):
        result = {'repo': True, 'vcs': 'hg', 'root': str(root), 'cwd': str(cwd)}
        if picker == 'trees' or not session:
            # Existing conversations switch by registered path; only Share creation needs a base revision.
            result.update(hgshares.locations(root, include_saved=True))
            if not session:
                result.update(hgflow.summary(root))
        else:
            result.update(hgflow.branch_view(root, fields='branch,closed'))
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
