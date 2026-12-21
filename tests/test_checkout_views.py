"""The visible checkout page shares its read with the composer and never runs a mutation."""
import os

from freehand import checkout_activity, gitflow, hgflow, hgshares, workbench
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get

client = git_client
mercurial = hg_client
repo = hg_repo


def test_summary_only_includes_requested_git_page(client, monkeypatch):
    root = client.hub.cwd
    git_repo(root)
    sid = create(client)
    index = root / '.git/index'
    old = index.read_bytes(), index.stat().st_mtime_ns
    (root / 'a.txt').write_text('local edits')
    assert get(client, 'git-summary', sid, cwd=root.parent, tab='Worktrees')[0] == 409
    with monkeypatch.context() as m:
        def hidden(*args):
            raise AssertionError('Read a hidden page')
        m.setattr(workbench, 'listed_worktrees', hidden)
        m.setattr(workbench, 'registered_worktrees', hidden)
        m.setattr(gitflow, 'main_worktree', hidden)
        m.setattr(workbench, 'git_history', hidden)
        status, changes = get(client, 'git-summary', sid, cwd=root, tab='Changes')
        assert status == 200 and changes['files'][0]['path'] == 'a.txt'
        assert not {'log', 'stashes', 'occupancy', 'trees'} & changes.keys()
    status, history = get(client, 'git-summary', sid, cwd=root, tab='History')
    assert status == 200 and 'initial' in history['log'] and 'files' not in history
    assert (index.read_bytes(), index.stat().st_mtime_ns) == old


def test_hg_history_skips_files_refs_and_does_not_register(mercurial, repo, monkeypatch):
    sid = create(mercurial)

    def hidden(*args):
        raise AssertionError('Read a hidden page')

    monkeypatch.setattr(hgflow, 'files', hidden)
    monkeypatch.setattr(hgflow, 'details', hidden)
    monkeypatch.setattr(hgshares, 'locations', hidden)
    status, page = get(mercurial, 'git-summary', sid, cwd=repo, tab='History')
    assert status == 200 and page['history'][0]['desc'] == 'initial'
    assert not {'files', 'refs', 'occupancy'} & page.keys()
    assert not hgshares.registry(repo).exists()


def test_git_dates_detached_and_untracked_files(client, tmp_path):
    from test_workbench import git
    root, other = client.hub.cwd, tmp_path / 'side'
    git_repo(root)
    git(root, 'worktree', 'add', '--detach', str(other))
    commit = int(git(root, 'log', '-1', '--format=%ct'))
    sid = create(client)
    folder = other / 'new'
    folder.mkdir()
    file = folder / 'file'
    file.write_text('new')
    (root / '.git/info/exclude').write_text('ignored/\n')
    (other / 'ignored').mkdir()
    ignored = other / 'ignored' / 'build'
    ignored.write_text('ignored')
    os.utime(ignored, (commit + 200, commit + 200))
    os.utime(file, (commit + 100, commit + 100))
    index = root / '.git/index'
    before = index.stat().st_mtime_ns
    summary = get(client, 'git-summary', sid, cwd=root, tab='Branches')[1]
    assert summary['branch_dates'] == {'main': commit}
    data = get(client, 'git-summary', sid, cwd=root, tab='Worktrees')[1]
    main, detached = data['trees']
    assert main['committed'] == detached['committed'] == commit
    assert main['modified'] is None and detached['modified'] == commit + 100
    assert data['occupancy'][str(root)]['conversation'] > 0
    assert index.stat().st_mtime_ns == before


def test_hg_bookmark_target_and_branch_tip_dates(mercurial, repo, tmp_path):
    from freehand import session
    from freehand.vcs import hg
    from test_hgshares import find_shares
    hg(repo, 'bookmark', 'start')
    hg(repo, 'bookmark', '--inactive')
    original = hgflow.history(repo)[0]['date'][0]
    (repo / 'code').write_text('second')
    hg(repo, 'commit', '-m', 'next', '-d', '1700000000 0')
    sid = create(mercurial)
    refs = get(mercurial, 'git-summary', sid, cwd=repo, tab='Branches')[1]['refs']
    assert refs['bookmarks'][0]['date'][0] == original
    assert refs['branches'][0]['date'][0] == 1700000000
    other = tmp_path / 'other'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(other))
    file = other / 'code'
    file.write_text('edits')
    rows = find_shares(mercurial, sid, repo)
    assert 'modified' not in rows[1] and 'committed' not in rows[1]
    session.set_trust(other, True)
    rows = get(mercurial, 'git-summary', sid, cwd=repo, tab='Worktrees')[1]['worktrees']
    assert rows[0]['committed'] == 1700000000 and rows[0]['modified'] is None
    assert rows[1]['modified'] == file.stat().st_mtime


def test_modified_skips_missing_entries_and_never_follows_links(tmp_path):
    root = tmp_path / 'working'
    root.mkdir()
    other = tmp_path / 'other'
    other.mkdir()
    (other / 'data').write_text('not ours')
    (root / 'linked').symlink_to(other, target_is_directory=True)
    files = [{'path': 'removed'}, {'path': '../other/data'}, {'path': 'linked/data'}]
    assert checkout_activity.modified(root, files) is None
