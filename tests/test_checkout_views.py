"""The visible checkout page shares its read with the composer and never runs a mutation."""
import os
import subprocess
from pathlib import Path

from freehand import checkout_activity, gitflow, hgflow, hgshares, session, workbench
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
    assert all('modified' not in row for row in data['trees'])
    assert 'conversation' not in data['occupancy'][str(root)]
    assert data['occupancy'][str(root)]['users'][0]['id'] == sid
    assert index.stat().st_mtime_ns == before


def test_hg_bookmark_target_and_branch_tip_dates(mercurial, repo, tmp_path):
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
    assert rows[0]['committed'] == rows[1]['committed'] == 1700000000
    assert all('modified' not in row for row in rows)
    hg(other, 'bookmark', 'another')
    rows = get(mercurial, 'git-summary', sid, cwd=repo, tab='Worktrees')[1]['worktrees']
    assert rows[1]['bookmark'] == 'another' and rows[1]['committed'] == 1700000000


def test_git_worktrees_only_read_refs_and_checkout_heads(client, tmp_path, monkeypatch):
    from test_workbench import git
    root = client.hub.cwd
    git_repo(root)
    git(root, 'switch', '-c', 'topic')
    git(root, 'remote', 'add', 'origin', 'https://example.invalid/project')
    for i in range(5):
        git(root, 'worktree', 'add', '-b', f'topic-{i}', str(tmp_path / f'checkout-{i}'))
    sid = create(client)
    calls = []
    run = subprocess.run

    def record(args, **kwargs):
        calls.append(args)
        assert args[0].endswith('git') and '--no-optional-locks' in args
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', record)
    status, page = get(client, 'git-summary', sid, cwd=root, tab='Worktrees')
    assert status == 200 and len(page['trees']) == 6 and page['branch'] == 'topic'
    assert all(tree['committed'] for tree in page['trees'])
    assert not {'changed', 'files', 'pr', 'quick', 'remotes', 'branches'} & page.keys()
    assert len(calls) == 3
    assert all(any(cmd in args for args in calls) for cmd in ('rev-parse', 'for-each-ref', 'worktree'))


def test_git_worktree_unborn_and_unique_detached_head(client, tmp_path, monkeypatch):
    from test_workbench import git
    root = client.hub.cwd
    git(root, 'init', '-b', 'main')
    sid = create(client)
    data = get(client, 'git-summary', sid, cwd=root, tab='Worktrees')[1]
    assert data['branch'] == 'main' and data['trees'][0]['committed'] is None
    git(root, 'commit', '--allow-empty', '-m', 'initial')
    other = tmp_path / 'side'
    git(root, 'worktree', 'add', '--detach', str(other))
    monkeypatch.setenv('GIT_COMMITTER_DATE', '1700000000 +0000')
    git(other, 'commit', '--allow-empty', '-m', 'detached')
    main, side = get(client, 'git-summary', sid, cwd=root, tab='Worktrees')[1]['trees']
    assert main['committed'] != side['committed'] == 1700000000


def test_worktree_users_include_enclosing_directories_but_skip_archived_aliases(tmp_path):
    root, nested, other = tmp_path / 'project', tmp_path / 'project' / 'nested', tmp_path / 'project-copy'
    sub = nested / 'src'
    sub.mkdir(parents=True)
    alias = tmp_path / 'alias'
    alias.symlink_to(sub, target_is_directory=True)
    d = session.create(alias, interactive=True)
    paths = [str(root), str(nested), str(other)]
    session.set_flag(d, 'archived', True)
    empty = {path: {'users': []} for path in paths}
    assert checkout_activity.occupancy(paths) == empty
    assert checkout_activity.occupancy(paths, running=lambda _: False) == empty
    session.set_flag(d, 'archived', False)
    rows = checkout_activity.occupancy(paths)
    for path in (root, nested):
        user, = rows[str(path)]['users']
        assert user['id'] == d.name and not user['archived']
    assert rows[str(other)]['users'] == []


def test_hg_worktree_listing_never_reads_file_status(mercurial, repo, monkeypatch):
    from test_workbench import post
    sid = create(mercurial)
    code, data = post(mercurial, 'git', sid, action='worktree-add', mode='folder', base='0')
    assert code == 200
    target = Path(data['share'])
    (target / 'code').write_text('dirty')
    (target / 'new').write_text('untracked')

    def hidden(*args):
        raise AssertionError('The worktree page does not need a separate summary or a file list')

    monkeypatch.setattr(hgflow, 'summary', hidden)
    monkeypatch.setattr(hgflow, 'files', hidden)
    code, data = get(mercurial, 'git-summary', sid, cwd=repo, tab='Worktrees')
    assert code == 200 and 'files' not in data
    here, other = data['worktrees']
    assert all('changes' not in row for row in (here, other))
    assert here['committed'] == other['committed'] == data['committed']
    assert here['branch'] == data['branch'] == data['assigned_branch'] == 'default' and data['main'] == str(repo)


def test_draft_recency_is_independent_of_worktree_panel(tmp_path, isolated_home, monkeypatch):
    folder = tmp_path / 'repo'
    folder.mkdir()
    paths = [str(folder)]
    assert checkout_activity.occupancy(paths, running=lambda _: False) == {str(folder): {'users': []}}
    d = session.create(folder, interactive=True)
    meta = d / '.state' / 'meta.json'
    meta.parent.mkdir(exist_ok=True)
    meta.write_text('{}')
    os.utime(meta, (1700000200, 1700000200))

    def no_title(*args):
        raise AssertionError('Draft should not read the transcript')

    with monkeypatch.context() as patch:
        patch.setattr(session, 'first_user_text', no_title)
        draft = checkout_activity.occupancy(paths, running=lambda _: False)[str(folder)]
        user, = draft['users']
        assert user['id'] == d.name and user['updated'] == 1700000200 and not user['running']
    session.set_title(d, 'Worktree test')
    panel = checkout_activity.occupancy(paths)[str(folder)]
    assert panel == {'users': [{'id': d.name, 'title': 'Worktree test', 'archived': False}]}


def test_occupancy_matches_repeated_folders_once_per_request(tmp_path, isolated_home, monkeypatch):
    from freehand import checkout_guard
    root = tmp_path / 'project'
    folder = root / 'nested'
    folder.mkdir(parents=True)
    sessions = [session.create(folder, interactive=True) for _ in range(3)]
    calls = []
    within = checkout_guard.within

    def counted(path, target):
        calls.append(target)
        return within(path, target)

    monkeypatch.setattr(checkout_guard, 'within', counted)
    for _ in range(2):
        calls.clear()
        groups = checkout_activity.occupancy([str(root), str(folder)], running=lambda _: False)
        assert calls == [folder, root]
        for group in groups.values():
            assert {u['id'] for u in group['users']} == {d.name for d in sessions}
            assert {u['id']: u['updated'] for u in group['users']} == {
                d.name: (d / 'session.json').stat().st_mtime for d in sessions}


def test_git_worktree_paths_use_server_separators(monkeypatch, tmp_path):
    from types import SimpleNamespace

    def listing(*args, **kwargs):
        end = '\0' if '-z' in args else '\n'
        return ''.join(f'worktree {path}{end}branch refs/heads/topic/sub{end}{end}' for path in paths)

    monkeypatch.setattr(workbench, 'git', listing)
    monkeypatch.setattr(workbench, 'read_git', listing)
    for sep, paths in [('\\', ['C:/中文 项目', 'D:/work/子目录', '//server/share/tree']), ('/', [r'/tmp/a\b'])]:
        monkeypatch.setattr(workbench, 'os', SimpleNamespace(sep=sep))
        expected = [path.replace('/', sep) for path in paths]
        rows = workbench.registered_worktrees(tmp_path, snapshot=True)
        assert [row['path'] for row in rows] == expected
        assert [row['worktree'] for row in workbench.listed_worktrees(tmp_path)] == expected
        assert all(row['branch'] == 'topic/sub' for row in rows)
