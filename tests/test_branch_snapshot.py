"""Composer candidates persist across requests; working state and mutations stay live."""
from freehand import branch_snapshot, hgflow, merge_target
from freehand.vcs import hg, HgError
from test_gitflow import linked
from test_hgshares import share
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, get, git, post

client = git_client
mercurial = hg_client
repo = hg_repo


def test_git_shared_candidates_keep_live_head_and_reject_deleted_name(client, monkeypatch):
    root, other, sid = linked(client)
    git(root, 'branch', 'gone')
    params = dict(cwd=root, picker='branches')
    first = get(client, 'checkout-picker', sid, **params)[1]
    git(root, 'branch', '-d', 'gone')
    git(root, 'branch', 'new')
    with monkeypatch.context() as m:
        def no_scan(root, *branches):
            assert branches, 'unexpected full ref list'
            return original(root, *branches)
        original = merge_target.local_heads
        m.setattr(merge_target, 'local_heads', no_scan)
        assert branch_snapshot.git(other, False)[0]['branches'] == first['branches']
        assert get(client, 'checkout-picker', sid, **params)[1]['branches'] == first['branches']
        targets = get(client, 'checkout-picker', sid, cwd=root, picker='targets', snapshot=1)[1]
        assert targets['branches'] == first['branches']
    code, error = post(client, 'git', sid, cwd=str(root), action='switch', branch='gone', candidate='branch')
    assert code == 409 and 'Refresh' in error['error']
    assert git(root, 'branch', '--show-current').strip() == 'main'
    latest = branch_snapshot.git(other, True)[0]
    assert 'new' in latest['branches'] and 'gone' not in latest['branches']
    assert get(client, 'checkout-picker', sid, **params)[1]['branches'] == latest['branches']
    git(root, 'switch', 'new')
    assert get(client, 'checkout-picker', sid, **params)[1]['branch'] == 'new'


def test_private_bookmarks_manual_refresh_and_failure(mercurial, repo, monkeypatch):
    hg(repo, 'bookmark', 'stable')
    c = share(mercurial, branch='topic')
    def read(picker='branches', **extra):
        return get(mercurial, 'checkout-picker', c.dir.name, cwd=c.cwd, picker=picker, **extra)
    target = dict(picker='targets', candidates=1, mainRoot=str(repo))
    own = read()[1]
    assert [b['bookmark'] for b in own['refs']['bookmarks']] == ['topic']
    main = read(**target)[1]
    assert [b['bookmark'] for b in main['refs'] if b['bookmark']] == ['stable']
    hg(repo, 'bookmark', '-i', 'public')
    hg(c.cwd, 'bookmark', 'private')
    hg(repo, 'branch', 'other')
    (repo / 'code').write_text('new branch')
    hg(repo, 'commit', '-m', 'other')
    with monkeypatch.context() as m:
        def broken(*args, **kwargs):
            raise HgError('Cannot load refs')
        m.setattr(hgflow, 'refs', broken)
        old = read()[1]
        assert old['bookmark'] == 'private' and old['refs']['branches'] == own['refs']['branches']
        assert read(**target)[1]['refs'] == main['refs']
        assert read(**target, refresh=1)[0] == 409
        assert read(**target)[1]['refs'] == main['refs']
    new = read(**target, refresh=1)[1]
    assert {r['bookmark'] for r in new['refs'] if r['bookmark']} == {'public', 'stable'}
    own = read()[1]['refs']
    assert 'other' in [r['branch'] for r in own['branches']]
    assert [b['bookmark'] for b in own['bookmarks']] == ['topic']
    updated = read(refresh=1)[1]['refs']['bookmarks']
    assert {b['bookmark'] for b in updated} == {'topic', 'private'}
    assert read(**target)[1]['refs'] == new['refs']
    code, error = post(mercurial, 'git', c.dir.name, cwd=str(c.cwd), action='switch', branch='default',
                       candidate='bookmark')
    assert code == 409 and 'Refresh' in error['error']
    assert hgflow.current(c.cwd)['bookmark'] == 'private'
