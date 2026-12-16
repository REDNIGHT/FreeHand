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


def git_conflict(root):
    import subprocess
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


def test_hg_conflict(mercurial, repo):
    sid = create(mercurial)
    (repo / 'code').write_text('incoming\n')
    hg(repo, 'commit', '-m', 'side')
    hg(repo, 'update', '-r', '0')
    (repo / 'code').write_text('local\n')
    hg(repo, 'commit', '-m', 'local')
    here, there = read(mercurial, sid, 'history')['heads']
    result = post(mercurial, 'git', sid, action='merge-head', base=here['node'], commit=there['node'], confirm=True)
    assert result[1]['result'] == 'conflict'
    check_conflict(mercurial, sid, 'code', 'initial\n')
    assert hg(repo, 'parents', '-T', '{rev} ').split() == ['2', '1']


def test_unshelve_conflict(mercurial, repo):
    sid = create(mercurial)
    code = repo / 'code'
    code.write_text('shelf\n')
    hg(repo, 'shelve', '-n', 'task')
    code.write_text('local\n')
    hg(repo, 'commit', '-m', 'local')
    shelf, = get(mercurial, 'hg-info', sid, cwd=repo, tab='shelves')[1]['shelves']
    status, response = post(mercurial, 'git', sid, action='unshelve', confirm=True, **shelf)
    assert status == 200 and response == {'result': 'conflict', 'unresolved': ['code']}
    assert read(mercurial, sid, 'conflicts')['unshelving']
    conflict = read(mercurial, sid, 'conflict', path='code')
    assert conflict['local'] == 'local\n' and conflict['other'] == 'shelf\n'
    status, response = post(mercurial, 'git', sid, action='resolve-file', confirm=True, path='code',
                            key=conflict['key'], text='reviewed\n')
    assert status == 200, response
    assert post(mercurial, 'git', sid, action='unshelve-continue', confirm=True)[0] == 200
    assert not read(mercurial, sid, 'conflicts')['unshelving']
    assert code.read_text() == 'reviewed\n' and not hg(repo, 'shelve', '-lq')
