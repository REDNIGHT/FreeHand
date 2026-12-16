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


def test_git_history_and_stash(client, tmp_path):
    root = client.hub.cwd
    init_git(root)
    sid = create(client)
    other = tmp_path / 'topic'
    git(root, 'worktree', 'add', '-b', 'topic', str(other))
    (other / 'a.txt').write_text('second\n')
    git(other, 'commit', '-am', 'side commit')
    base, tip = [git(p, 'rev-parse', 'HEAD').strip() for p in (root, other)]
    data = read(client, sid, 'history')
    assert 'side commit' in data['graph'] and data['heads'] == [{'name': 'topic', 'node': tip}]
    assert '+second' in read(client, sid, 'compare', base=base, target=tip)['patch']
    assert get(client, 'vcs-review', sid, cwd=root, view='compare', base='HEAD', target=tip)[0] == 400
    assert get(client, 'vcs-review', sid, cwd=other, view='overview')[0] == 409
    rows = read(client, sid, 'overview')['rows']
    assert not rows[0]['pending'] and rows[1]['ahead'] == 1
    for name in ('one', 'two'):
        (root / 'extra').write_text(name)
        assert post(client, 'git', sid, action='stash-create', message=name)[0] == 200
    last, first = read(client, sid, 'stashes')['stashes']
    assert '+one' in read(client, sid, 'stash-show', **first)['patch']
    assert post(client, 'git', sid, action='stash-drop', **first)[0] == 400
    status, response = post(client, 'git', sid, action='stash-apply', confirm=True, **first)
    assert status == 200, response
    assert (root / 'extra').read_text() == 'one'
    assert post(client, 'git', sid, action='stash-restore', confirm=True, **last)[0] == 409
    (root / 'extra').unlink()
    assert post(client, 'git', sid, action='stash-drop', confirm=True, **last)[0] == 200
    assert post(client, 'git', sid, action='stash-drop', confirm=True, **last)[0] == 409
    first, = read(client, sid, 'stashes')['stashes']
    assert post(client, 'git', sid, action='stash-restore', confirm=True, **first)[0] == 200
    assert (root / 'extra').read_text() == 'one'


def test_hg_history_and_integration(mercurial, repo):
    sid = create(mercurial)
    (repo / 'code').write_text('second\n')
    hg(repo, 'commit', '-m', 'side commit')
    data = read(mercurial, sid, 'history')
    assert 'side commit' in data['graph']
    tip = data['heads'][0]['node']
    assert '+second' in read(mercurial, sid, 'compare', base='0', target=tip)['patch']
    hg(repo, 'update', '-r', '0')
    current, = read(mercurial, sid, 'overview')['rows']
    assert not current['pending']
    args = dict(action='merge-head', commit=tip, confirm=True)
    assert post(mercurial, 'git', sid, base=tip, **args)[0] == 409
    (repo / 'extra').write_text('unknown')
    assert post(mercurial, 'git', sid, base=current['node'], **args)[0] == 409
    (repo / 'extra').unlink()
    status, result = post(mercurial, 'git', sid, base=current['node'], **args)
    assert status == 200 and result['result'] == 'fast-forward'
    assert (repo / 'code').read_text() == 'second\n'
