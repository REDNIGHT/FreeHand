"""First-turn Mercurial proposals use the chosen checkout and never merge or move a bookmark implicitly."""
import pytest

from freehand import hgflow, merge_target, workbench
from freehand.vcs import hg
from test_checkout_draft import proposal, submit
from test_mercurial import client as hg_client, repo as hg_repo

client = hg_client
repo = hg_repo


def saved(client, data):
    code, made = submit(client, data)
    assert code == 200, made
    c = client.hub.controller(made['id'])
    return workbench.read_json(c.dir / merge_target.FILE)


def target(data, kind, name):
    return {k: data[k] for k in ('node', 'path', 'identity')} | {'kind': kind, 'name': name}


def test_deactivate_keeps_bookmark_and_target(client, repo):
    hg(repo, 'bookmark', 'keep')
    data = proposal(client, action='deactivate')
    before = hg(repo, 'log', '-r', 'keep', '-T', '{node}')
    data['target'] = target(data, 'bookmark', 'keep')
    assert data['bookmark'] == 'keep'
    result = saved(client, data)
    assert result['hgRef'] == {'kind': 'bookmark', 'name': 'keep', 'path': str(repo)}
    assert result['hg'] == {}
    assert hgflow.current(repo)['bookmark'] == ''
    assert hg(repo, 'log', '-r', 'keep', '-T', '{node}') == before
    assert submit(client, data)[0] == 409


@pytest.mark.parametrize('branch,mark', [('task', ''), ('task', 'review'), ('', 'review')])
def test_new_refs_are_independent(client, repo, branch, mark):
    hg(repo, 'bookmark', 'original')
    data = proposal(client, action='create', newBranch=branch, newBookmark=mark)
    assert saved(client, data) == {'hg': {}}
    here = hgflow.current(repo)
    assert here['branch'] == (branch or 'default')
    assert here['bookmark'] == mark
    assert here['node'] == data['node'] and here['new_branch'] == bool(branch)
    assert hg(repo, 'log', '-r', 'original', '-T', '{node}') == here['node']


def test_validate_before_changing_repo(client, repo):
    hg(repo, 'bookmark', 'busy')
    data = proposal(client, action='create', newBranch='task', newBookmark='busy')
    assert submit(client, data)[0] == 409
    stale = target(data, 'branch', 'default') | {'node': '0' * 40}
    assert submit(client, data | {'newBookmark': 'unused', 'target': stale})[0] == 409
    (repo / 'untracked').touch()
    assert submit(client, data | {'newBookmark': 'unused'})[0] == 409
    assert hgflow.current(repo)['branch'] == 'default' and hgflow.current(repo)['bookmark'] == 'busy'


def test_share_target_is_bound_only_to_an_exact_checkout(client, repo):
    hg(repo, 'bookmark', 'trunk')
    data = proposal(client, action='share', mode='folder')
    data['target'] = target(data, 'branch', 'default')
    result = saved(client, data)
    assert result['hg'] == {'path': str(repo), 'branch': 'default', 'bookmark': 'trunk'}
    assert hgflow.current(repo)['bookmark'] == 'trunk'
    other = proposal(client, 1, action='create', newBookmark='private', target=data['target'])
    assert saved(client, other)['hg'] == result['hg']
    assert hgflow.current(repo)['bookmark'] == 'trunk'


def test_share_branch_and_bookmark_never_modify_source(client, repo):
    hg(repo, 'bookmark', 'original')
    data = proposal(client, action='share', mode='branch', branch='trial', alsoBookmark='trial-review')
    code, made = submit(client, data)
    assert code == 200, made
    checkout = client.hub.controller(made['id']).cwd
    assert checkout != repo
    here = hgflow.current(checkout)
    assert here['branch'] == 'trial' and here['bookmark'] == 'trial-review'
    assert hgflow.current(repo)['bookmark'] == 'original'
    assert 'trial' not in hg(repo, 'branches', '-T', '{branch}\n').splitlines()


def test_revalidate_start_and_switch_to_bookmarks_branch(client, repo):
    hg(repo, 'bookmark', 'test-base')
    data = proposal(client, action='create', newBookmark='new-review')
    data['start'] = {'kind': 'bookmark', 'name': 'test-base', 'node': data['node']}
    hg(repo, 'branch', 'stable')
    (repo / 'code').write_text('second\n')
    hg(repo, 'commit', '-m', 'second')
    hg(repo, 'update', 'default')
    data['bookmark'] = ''
    assert submit(client, data)[0] == 409
    assert hgflow.current(repo)['branch'] == 'default'
    row = hgflow.branch_view(repo)['refs']['bookmarks'][0]
    assert row['branch'] == 'stable' and row['bookmark'] == 'test-base'
    data['start']['node'] = row['node']
    saved(client, data)
    here = hgflow.current(repo)
    assert here['branch'] == 'stable' and here['bookmark'] == 'new-review'


def test_first_binding_reuses_verified_named_branch(client, repo, monkeypatch):
    from freehand import conversation_branch, hgshares
    hgshares.bind(repo, {'vcs': 'hg', 'mode': 'bookmark', 'branch': 'review'})
    data = proposal(client, 1)
    calls = []
    read = hgflow.current

    def counted(folder):
        calls.append(folder)
        return read(folder)

    def unexpected(*args):
        raise AssertionError('Do not re-read a branch already verified by the binder')

    monkeypatch.setattr(hgflow, 'current', counted)
    monkeypatch.setattr(conversation_branch, 'current', unexpected)
    code, made = submit(client, data)
    assert code == 200, made
    controller = client.hub.controller(made['id'])
    assert calls == [controller.cwd]
    assert conversation_branch.assigned(controller.dir, controller.cwd) == 'default'
    assert data['bookmark'] == 'review'


def test_share_directory_validation_in_draft_and_panel(client, repo):
    from test_workbench import create, post
    data = proposal(client, action='share', mode='folder', directory='../bad')
    assert submit(client, data)[0] == 400
    sid = create(client)
    assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='/bad')[0] == 400
    assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='.hg')[0] == 400
    assert submit(client, data | {'directory': 'custom'})[0] == 200
    assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='custom')[0] == 409


def test_draft_current_branch_as_mainline(client, repo):
    hg(repo, 'bookmark', 'trunk')
    data = proposal(client)
    data['target'] = target(data, 'branch', 'default')
    result = saved(client, data)
    assert result['hg'] == {'path': str(repo), 'branch': 'default', 'bookmark': 'trunk'}


@pytest.mark.parametrize('kind,name', [('branch', 'default'), ('bookmark', 'trunk')])
def test_use_follows_moving_hg_mainline_without_switching_it(client, repo, kind, name):
    from freehand import hgshares
    hg(repo, 'bookmark', 'trunk')
    hgshares.bind(repo, {'vcs': 'hg', 'mode': 'folder'})
    main = proposal(client)
    data = proposal(client, 1, target=target(main, kind, name))
    (repo / 'code').write_text('new mainline commit')
    hg(repo, 'commit', '-m', 'advance mainline')
    before = hgflow.current(repo)
    assert before['node'] != main['node']
    result = saved(client, data)
    assert result['hg'] == {'path': str(repo), 'branch': 'default', 'bookmark': 'trunk'}
    assert result['hgRef']['name'] == name and hgflow.current(repo) == before
    assert submit(client, data | {'target': data['target'] | {'identity': 'replaced'}})[0] == 409
