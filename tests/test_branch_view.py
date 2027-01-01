"""The Branches tab reads only local refs and the checkout needed for its heading and actions."""
import subprocess
import threading

from freehand import checkout_activity, conversation_branch, gitflow, hgshares, workbench
from freehand.vcs import hg
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get, git, post

client = git_client
mercurial = hg_client
repo = hg_repo


def forbid_unrelated(monkeypatch):
    def unexpected(*args, **kwargs):
        raise AssertionError('Unexpected work outside the branch view')

    monkeypatch.setattr(checkout_activity, 'occupancy', unexpected)
    monkeypatch.setattr(hgshares, 'locations', unexpected)
    monkeypatch.setattr(gitflow, 'pull_request', unexpected)
    monkeypatch.setattr(workbench, 'scripts', unexpected)


def test_git_branch_view_batches_local_refs_and_handles_ambiguous_names(client, monkeypatch):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'switch', '-c', 'topic/中文')
    git(root, 'tag', 'topic/中文')
    git(root, 'remote', 'add', 'origin', 'https://example.invalid/repo')
    sid = create(client)
    oid = git(root, 'rev-parse', 'HEAD').strip()
    stamp = int(git(root, 'log', '-1', '--format=%ct'))
    forbid_unrelated(monkeypatch)
    calls = []
    run = subprocess.run

    def trace(args, **kwargs):
        calls.append(args)
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', trace)
    assert get(client, 'git-summary', sid, cwd=root.parent, tab='Branches')[0] == 409
    assert not calls
    status, page = get(client, 'git-summary', sid, cwd=root, tab='Branches')
    assert status == 200 and page['branch'] == 'topic/中文'
    assert page['branches'] == ['main', 'topic/中文']
    assert page['branch_commits'] == dict.fromkeys(page['branches'], oid)
    assert page['branch_dates'] == dict.fromkeys(page['branches'], stamp)
    assert not {'changed', 'worktrees', 'quick', 'remotes', 'pr', 'occupancy'} & page.keys()
    assert len(calls) == 2 and 'rev-parse' in calls[0] and 'for-each-ref' in calls[1]
    assert all('--no-optional-locks' in args for args in calls)


def test_git_branch_view_unborn_detached_and_tracking(client):
    root = client.hub.cwd
    git(root, 'init', '-b', 'main')
    sid = create(client)

    def read():
        status, page = get(client, 'git-summary', sid, cwd=root, tab='Branches')
        assert status == 200
        return page

    unborn = read()
    assert unborn['branch'] == 'main' and not unborn['branches']
    git(root, 'commit', '--allow-empty', '-m', 'first')
    git(root, 'switch', '-c', 'tracking', '--track', 'main')
    git(root, 'commit', '--allow-empty', '-m', 'next')
    tracking = read()
    assert (tracking['upstream'], tracking['ahead'], tracking['behind']) == ('main', 1, 0)
    git(root, 'switch', '--detach')
    detached = read()
    assert detached['branch'] == '' and detached['branches'] == tracking['branches']


def test_merge_rejects_changed_source_and_target_tips(client):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'topic')
    sid = create(client)
    node = git(root, 'rev-parse', 'HEAD').strip()
    confirmed = dict(action='merge', branch='refs/heads/topic', source_node=node,
                     expected_branch='main', expected_node=node, expected_root=str(root), expected_cwd=str(root))
    git(root, 'commit', '--allow-empty', '-m', 'advanced target')
    assert post(client, 'git', sid, **confirmed)[0] == 409
    confirmed['expected_node'] = git(root, 'rev-parse', 'HEAD').strip()
    git(root, 'switch', 'topic')
    git(root, 'commit', '--allow-empty', '-m', 'advanced source')
    git(root, 'switch', 'main')
    assert post(client, 'git', sid, **confirmed)[0] == 409
    assert git(root, 'rev-parse', 'HEAD').strip() == confirmed['expected_node']


def test_git_cleanup_context_uses_selected_mainline_and_tip_committer_time(client, monkeypatch):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'release')
    git(root, 'switch', '-c', 'newer')
    monkeypatch.setenv('GIT_COMMITTER_DATE', '2023-03-04T05:06:07+00:00')
    git(root, 'commit', '--allow-empty', '--date=2020-01-01T00:00:00Z', '-m', 'different dates')
    sid = create(client)
    c = client.hub.controller(sid)
    conversation_branch.save_merge(c.dir, {'target': 'release'})
    assert get(client, 'git-cleanup-context', sid, cwd=root.parent)[0] == 409
    status, result = get(client, 'git-cleanup-context', sid, cwd=root)
    assert status == 200 and result['mainline'] == 'release' and result['branch'] == 'newer'
    assert result['root'] == str(root) and result['settings'] == str(c.dir / conversation_branch.FILE)
    assert set(result['branches']) == {'main', 'release', 'newer'}
    assert result['branches']['newer'] == int(git(root, 'log', '-1', '--format=%ct'))
    assert result['branches']['newer'] != int(git(root, 'log', '-1', '--format=%at'))
    conversation_branch.save_merge(c.dir, {'target': ''})
    assert get(client, 'git-cleanup-context', sid, cwd=root)[0] == 409


def test_hg_branch_view_only_runs_three_concurrent_local_reads(mercurial, repo, monkeypatch):
    sid = create(mercurial)
    hg(repo, 'branch', 'closed')
    hg(repo, 'commit', '-m', 'new')
    hg(repo, 'commit', '--close-branch', '-m', 'end')
    hg(repo, 'update', '-r', '0')
    hg(repo, 'bookmark', 'active')
    hg(repo, 'branch', 'pending')
    forbid_unrelated(monkeypatch)
    barrier = threading.Barrier(3)
    calls = []
    run = subprocess.run

    def concurrent(args, **kwargs):
        assert args[:2] == ['hg', '--noninteractive'] and kwargs['env']['HGRCSKIPREPO'] == '1'
        calls.append(args[2])
        barrier.wait(timeout=5)
        return run(args, **kwargs)

    monkeypatch.setattr(subprocess, 'run', concurrent)
    status, page = get(mercurial, 'git-summary', sid, cwd=repo, tab='Branches')
    assert status == 200 and sorted(calls) == ['bookmarks', 'branches', 'log']
    assert page['branch'] == 'pending' and page['new_branch'] and not page['merging']
    assert not {'files', 'worktrees', 'paths', 'occupancy'} & page.keys()
    bookmark, = page['refs']['bookmarks']
    assert bookmark['active'] and bookmark['bookmark'] == page['bookmark'] == 'active'
    assert bookmark['node'] == page['node'] and bookmark['date'][0] == page['committed']
    closed = next(b for b in page['refs']['branches'] if b['branch'] == 'closed')
    assert closed['closed'] and closed['date'] and closed['node'] != page['node']


def test_hg_cleanup_context_uses_mainline_identity_and_checkout_bookmarks(mercurial, repo):
    from test_hgshares import share

    hg(repo, 'bookmark', 'mainline')
    c = share(mercurial, branch='private-ref')
    sid = c.dir.name
    conversation_branch.save_merge(c.dir, {'hgRef': {'kind': 'bookmark', 'name': 'mainline', 'path': str(repo)}})
    assert get(mercurial, 'hg-cleanup-context', sid, cwd=repo)[0] == 409
    status, result = get(mercurial, 'hg-cleanup-context', sid, cwd=c.cwd)
    assert status == 200
    assert result['root'] == str(c.cwd) and result['mainRoot'] == str(repo)
    assert result['mainline'] == {'path': str(repo), 'branch': 'default', 'bookmark': 'mainline'}
    assert result['mainlineNode'] == hg(repo, 'log', '-r', 'mainline', '-T', '{node}')
    assert result['shares'] == str(hgshares.registry(repo))
    bookmark, = result['refs']['bookmarks']
    assert bookmark['bookmark'] == 'private-ref' and bookmark['active'] and bookmark['date']
    conversation_branch.save_merge(c.dir, {'hg': {}})
    assert get(mercurial, 'hg-cleanup-context', sid, cwd=c.cwd)[0] == 409
