"""Fast composer reads do not depend on workbench tab data or a remote."""
import threading

from freehand import checkout_activity, gitflow, hgflow, hgshares, session, workbench
from freehand.vcs import HgError, hg
from test_gitflow import linked
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get, git

client = git_client
mercurial = hg_client
repo = hg_repo


def test_git_menus_only_read_local_choices(client, monkeypatch):
    root, target, sid = linked(client)
    git(root, 'switch', '-c', 'working')
    git(root, 'remote', 'add', 'origin', 'https://example.invalid/example/repo')
    git(root, 'tag', 'main')
    requests = []
    run = workbench.run

    def trace(cwd, args, *a, **kw):
        requests.append(args)
        return run(cwd, args, *a, **kw)

    def unexpected(*args, **kwargs):
        raise AssertionError('A menu must not read the panel or remote')

    monkeypatch.setattr(workbench, 'run', trace)
    monkeypatch.setattr(gitflow, 'summary', unexpected)
    monkeypatch.setattr(gitflow, 'pull_request', unexpected)
    monkeypatch.setattr(checkout_activity, 'git_trees', unexpected)
    monkeypatch.setattr(checkout_activity, 'occupancy', unexpected)
    assert get(client, 'checkout-picker', sid, cwd=target, picker='trees')[0] == 409
    assert get(client, 'checkout-picker', sid, cwd=root, picker='other')[0] == 400
    assert get(client, 'checkout-picker', sid, cwd=target, picker='current')[0] == 409
    assert get(client, 'checkout-picker', sid, cwd=root, picker='current') == (
        200, {'cwd': str(root), 'branch': 'working', 'assigned_branch': 'main', 'aiCommit': False})
    assert len(requests) == 1 and requests[0][-2:] == ['branch', '--show-current']
    for picker in ('trees', 'branches'):
        requests.clear()
        code, data = get(client, 'checkout-picker', sid, cwd=root, picker=picker, tab='Worktrees')
        assert code == 200 and data['branch'] == 'working' and data['cwd'] == str(root)
        assert len(requests) == 2 and not any('status' in args or 'remote' in args for args in requests)
        if picker == 'trees':
            assert data['worktrees'] == [{'path': str(target), 'branch': 'feature/native'}]
        else:
            assert set(data['branches']) == {'main', 'working', 'feature/native'}
    git(root, 'switch', '--detach')
    assert get(client, 'checkout-picker', sid, cwd=root, picker='branches')[1]['branch'] == ''


def test_hg_menus_skip_activity_and_query_refs_concurrently(mercurial, repo, monkeypatch):
    sid = create(mercurial)
    hg(repo, 'bookmark', 'active')
    gate = threading.Barrier(3)
    original = hgflow.hg

    def concurrent(root, cmd, *args, **kwargs):
        assert cmd in ('log', 'branches', 'bookmarks')
        gate.wait(timeout=5)
        return original(root, cmd, *args, **kwargs)

    monkeypatch.setattr(hgflow, 'hg', concurrent)
    code, trees = get(mercurial, 'checkout-picker', sid, cwd=repo, picker='trees')
    assert code == 200 and trees['worktrees'][0]['path'] == str(repo)
    assert not gate.n_waiting and 'refs' not in trees
    def no_shares(*args, **kwargs):
        raise AssertionError('Branch menus must not scan neighbouring Shares')

    monkeypatch.setattr(hgshares, 'locations', no_shares)
    code, refs = get(mercurial, 'checkout-picker', sid, cwd=repo, picker='branches')
    assert code == 200 and refs['bookmark'] == 'active'
    assert refs['refs']['branches'][0]['branch'] == 'default'
    assert refs['refs']['bookmarks'][0]['bookmark'] == 'active'


def test_new_git_repository_and_subdirectory(client):
    root = client.hub.cwd
    git(root, 'init', '-b', 'initial')
    for kind in ('trees', 'branches'):
        status, data = get(client, 'checkout-picker', folder=root, picker=kind)
        assert status == 200 and data['branch'] == 'initial'
    nested = root / 'sub'
    nested.mkdir()
    session.set_trust(nested, True)
    sid = client.hub.create(nested).dir.name
    status, data = get(client, 'checkout-picker', sid, cwd=nested, picker='branches')
    assert status == 200 and data['root'] == str(root) and data['cwd'] == str(nested)


def test_missing_hg_hides_automatic_choices_but_not_repository_errors(mercurial, repo, monkeypatch):
    def broken(root):
        raise HgError('Cannot read the checkout')

    monkeypatch.setattr(hgflow, 'branch_view', broken)
    code, listing = get(mercurial, 'checkout-picker', folder=repo, picker='draft')
    assert code == 200 and 'refs' not in listing['worktrees'][0]
    code, error = get(mercurial, 'checkout-picker', folder=repo, picker='hg-refs', root=repo,
                      path=repo, identity=listing['worktrees'][0]['identity'])
    assert code == 409 and error['error'] == 'Cannot read the checkout'
    monkeypatch.setenv('PATH', '')
    assert get(mercurial, 'checkout-picker', folder=repo, picker='draft') == (200, {'repo': False})
    assert get(mercurial, 'git-summary', folder=repo) == (200, {'repo': False})


def test_draft_lists_hg_before_reading_only_the_requested_share(mercurial, repo, monkeypatch):
    from pathlib import Path
    for name in ('one', 'two'):
        hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': name}, prefer_name=True)
    reads = []
    original = hgflow.branch_view

    def counted(folder):
        reads.append(folder)
        return original(folder)

    monkeypatch.setattr(hgflow, 'branch_view', counted)
    code, listing = get(mercurial, 'checkout-picker', folder=repo, picker='draft')
    assert code == 200 and len(listing['worktrees']) == 3
    assert not reads and all('refs' not in row for row in listing['worktrees'])
    row = listing['worktrees'][1]
    args = dict(folder=repo, picker='hg-refs', root=repo, path=row['path'], identity=row['identity'])
    assert get(mercurial, 'checkout-picker', **(args | {'identity': 'replaced'}))[0] == 409
    assert get(mercurial, 'checkout-picker', **(args | {'path': repo.parent}))[0] == 409
    code, result = get(mercurial, 'checkout-picker', **args)
    assert code == 200 and result['bookmark'] == Path(row['path']).name
    assert reads == [Path(row['path'])]
