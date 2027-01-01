"""Shared review operations against local disposable repositories."""
from freehand.vcs import hg
from test_gitflow import client as git_client, repo as init_git
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, get, git, post

client = git_client
mercurial = hg_client
repo = hg_repo


def read(client, sid, view, **kwargs):
    status, data = get(client, 'vcs-review', sid, cwd=str(client.hub.cwd), view=view, **kwargs)
    assert status == 200, data
    return data


def test_git_review_only_exposes_conflicts(client):
    root = client.hub.cwd
    init_git(root)
    sid = create(client)
    node = git(root, 'rev-parse', 'HEAD').strip()
    for view in ('history', 'compare', 'overview', 'stashes', 'stash-show'):
        assert get(client, 'vcs-review', sid, cwd=root, view=view, base=node, target=node)[0] == 400
    (root / 'extra').write_text('untracked')
    assert post(client, 'git', sid, action='stash')[0] == 200
    assert not (root / 'extra').exists()
    for action in ('stash-create', 'stash-apply', 'stash-restore', 'stash-drop'):
        assert post(client, 'git', sid, action=action, message='unused', confirm=True)[0] == 400
    assert post(client, 'git', sid, action='stash-pop')[0] == 200
    assert (root / 'extra').read_text() == 'untracked'


def test_hg_review_actions_removed(mercurial, repo):
    sid = create(mercurial)
    for view in ('history', 'compare', 'overview', 'conflicts', 'conflict'):
        assert get(mercurial, 'vcs-review', sid, cwd=repo, view=view, base='0', target='0')[0] == 400
    assert post(mercurial, 'git', sid, action='merge-head', confirm=True)[0] == 400
    assert get(mercurial, 'vcs-review', sid, cwd=repo.parent, view='conflicts')[0] == 409


def git_conflict(root):
    import subprocess
    if not (root / '.git').exists():
        init_git(root)
    git(root, 'switch', '-c', 'side')
    (root / 'a.txt').write_text('incoming\n')
    git(root, 'commit', '-am', 'side')
    git(root, 'switch', 'main')
    (root / 'a.txt').write_text('local\n')
    git(root, 'commit', '-am', 'local')
    try:
        git(root, 'merge', 'side')
    except subprocess.CalledProcessError as exc:
        assert exc.returncode == 1


def check_conflict(client, sid, name, ancestor):
    root = client.hub.cwd
    assert read(client, sid, 'conflicts')['paths'] == [name]
    assert get(client, 'vcs-review', sid, cwd=root, view='conflict', path='../outside')[0] == 409
    data = read(client, sid, 'conflict', path=name)
    assert (data['local'], data['base'], data['other']) == ('local\n', ancestor, 'incoming\n')
    opts = dict(action='resolve-file', confirm=True, key=data['key'], path=name)
    assert post(client, 'git', sid, text=data['working'], **opts)[0] == 400
    (root / name).write_text('changed outside')
    assert post(client, 'git', sid, text='reviewed\n', **opts)[0] == 409
    assert (root / name).read_text() == 'changed outside'
    opts['key'] = read(client, sid, 'conflict', path=name)['key']
    status, response = post(client, 'git', sid, text='reviewed\n', **opts)
    assert status == 200, response
    assert (root / name).read_text() == 'reviewed\n'
    assert read(client, sid, 'conflicts')['paths'] == []


def test_git_conflict(client):
    root = client.hub.cwd
    git_conflict(root)
    check_conflict(client, create(client), 'a.txt', 'one\n')
    assert git(root, 'diff', '--cached', '--name-only').strip() == 'a.txt'
    assert git(root, 'log', '-1', '--format=%s').strip() == 'local'


def hg_conflict(repo):
    (repo / 'code').write_text('incoming\n')
    hg(repo, 'commit', '-m', 'side')
    hg(repo, 'update', '-r', '0')
    (repo / 'code').write_text('local\n')
    hg(repo, 'commit', '-m', 'local')
    hg(repo, 'merge', '-r', '1', '--tool', 'internal:merge', allowed=(1,))


def test_hg_conflict_cannot_be_edited_from_panel(mercurial, repo):
    sid = create(mercurial)
    hg_conflict(repo)
    before = (repo / 'code').read_bytes()
    assert post(mercurial, 'git', sid, action='resolve-file', path='code', text='edit', confirm=True)[0] == 400
    assert (repo / 'code').read_bytes() == before
    assert 'U code' in hg(repo, 'resolve', '--list')
    assert hg(repo, 'parents', '-T', '{rev} ').split() == ['2', '1']
