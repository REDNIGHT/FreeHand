"""First-turn Mercurial proposals use the chosen checkout and never merge or move a bookmark implicitly."""
import pytest

from freehand import conversation_branch, hgflow, hgshares
from freehand.vcs import hg
from test_checkout_draft import proposal, submit
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create

client = hg_client
repo = hg_repo


def saved(client, data):
    code, made = submit(client, data)
    assert code == 200, made
    c = client.hub.controller(made['id'])
    return conversation_branch.merge_prefs(c.dir)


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


def test_new_bookmark_preserves_branch(client, repo):
    hg(repo, 'bookmark', 'original')
    data = proposal(client, action='bookmark', newBookmark='review')
    assert saved(client, data) == {'hg': {}}
    here = hgflow.current(repo)
    assert here['branch'] == 'default' and here['bookmark'] == 'review'
    assert here['node'] == data['node'] and not here['new_branch']
    assert hg(repo, 'log', '-r', 'original', '-T', '{node}') == here['node']


@pytest.mark.parametrize('action', ['branch', 'bookmark'])
def test_new_ref_preserves_unrelated_work(client, repo, action):
    data = proposal(client, action=action, **{'branch' if action == 'branch' else 'newBookmark': 'topic'})
    (repo / 'untracked').write_text('mine')
    (repo / 'code').write_text('edited')
    assert submit(client, data)[0] == 200
    assert hgflow.current(repo)[action] == 'topic'
    assert (repo / 'untracked').read_text() == 'mine' and (repo / 'code').read_text() == 'edited'


def test_validate_before_changing_repo(client, repo):
    hg(repo, 'bookmark', 'busy')
    data = proposal(client, action='bookmark', newBookmark='busy')
    assert submit(client, data)[0] == 409
    stale = target(data, 'branch', 'default') | {'node': '0' * 40}
    assert submit(client, data | {'newBookmark': 'unused', 'target': stale})[0] == 409
    assert hgflow.current(repo)['branch'] == 'default' and hgflow.current(repo)['bookmark'] == 'busy'


def test_share_target_is_bound_only_to_an_exact_checkout(client, repo):
    hg(repo, 'bookmark', 'trunk')
    hgshares.bind(repo, {'vcs': 'hg', 'mode': 'folder'})
    data = proposal(client, 1, target=target(proposal(client), 'branch', 'default'))
    result = saved(client, data)
    assert result['hg'] == {'path': str(repo), 'branch': 'default', 'bookmark': 'trunk'}
    assert hgflow.current(repo)['bookmark'] == 'trunk'
    other = proposal(client, 1, action='bookmark', newBookmark='private', target=data['target'])
    assert saved(client, other)['hg'] == result['hg']
    assert hgflow.current(repo)['bookmark'] == 'trunk'


def test_first_send_rejects_obsolete_share_and_branch_requests(client, repo):
    data = proposal(client)
    assert submit(client, {'vcs': 'hg', 'mode': 'folder'})[0] == 400
    assert submit(client, data | {'action': 'share', 'mode': 'folder'})[0] == 409
    assert submit(client, data | {'action': 'create', 'newBranch': 'trial'})[0] == 409
    assert hgflow.current(repo)['branch'] == 'default'
    assert not hgshares.registry(repo).exists()


def test_bookmark_cannot_switch_to_another_branch(client, repo):
    hg(repo, 'bookmark', 'test-base')
    data = proposal(client, action='bookmark', newBookmark='new-review')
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
    assert submit(client, data)[0] == 409
    here = hgflow.current(repo)
    assert here['branch'] == 'default' and not here['bookmark']


def test_first_binding_reuses_verified_named_branch(client, repo, monkeypatch):
    from freehand import conversation_branch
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


def test_share_directory_validation_in_panel(client, repo):
    from test_workbench import create, post
    sid = create(client)
    assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='/bad')[0] == 400
    assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='.hg')[0] == 400
    assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='custom')[0] == 200
    assert post(client, 'git', sid, action='worktree-add', mode='folder', directory='custom')[0] == 409


def test_draft_current_branch_as_mainline(client, repo):
    hg(repo, 'bookmark', 'trunk')
    data = proposal(client)
    data['target'] = target(data, 'branch', 'default')
    result = saved(client, data)
    assert result['hg'] == {'path': str(repo), 'branch': 'default', 'bookmark': 'trunk'}


@pytest.mark.parametrize('kind,name', [('branch', 'default'), ('bookmark', 'trunk')])
def test_use_follows_moving_hg_mainline_without_switching_it(client, repo, kind, name):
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


def test_typed_hg_branch_and_share_on_first_send(client, repo):
    data = proposal(client, action='branch', branch='trial')
    assert hgflow.current(repo)['branch'] == 'default'
    assert submit(client, data)[0] == 200
    assert hgflow.current(repo)['branch'] == 'trial'
    data = proposal(client, action='worktree', branch='review', directory='review-files')
    code, result = submit(client, data)
    assert code == 200, result
    tree = client.hub.controller(result['id']).cwd
    assert tree.name == 'review-files' and hgflow.current(tree)['branch'] == 'review'
    assert hgflow.current(repo)['branch'] == 'trial'


@pytest.mark.parametrize('action', ['branch', 'worktree'])
def test_creation_uses_current_hg_revision(client, repo, action):
    data = proposal(client, action=action, directory='review-files', branch='review')
    data['target'] = target(data, 'branch', 'default')
    (repo / 'code').write_text('new revision')
    hg(repo, 'commit', '-m', 'advance after opening draft')
    tip = hgflow.current(repo)['node']
    assert tip != data['node']
    code, result = submit(client, data)
    assert code == 200, result
    c = client.hub.controller(result['id'])
    here = hgflow.current(c.cwd)
    assert here['node'] == tip and here['branch'] == 'review'
    assert (c.cwd / 'code').read_text() == 'new revision'
    assert conversation_branch.merge_prefs(c.dir)['hgRef']['name'] == 'default'


def test_child_follows_moving_target_but_rejects_changed_parent_bookmark(client, repo):
    hg(repo, 'bookmark', 'work')
    parent = create(client)
    data = proposal(client, action='worktree', directory='review', branch='review', fromParent=True)
    request = {'cwd': str(repo), 'parent': parent, 'worktree': data}
    data['target'] = target(data, 'bookmark', 'work')
    (repo / 'code').write_text('parent change')
    hg(repo, 'commit', '-m', 'advance bookmark')
    hg(repo, 'bookmark', 'other')
    code, result = client.request('/api/sessions', request)
    assert code == 409 and 'Active bookmark changed' in result['error']
    assert not hgshares.registry(repo).exists()
    hg(repo, 'update', 'work')
    code, result = client.request('/api/sessions', request)
    assert code == 200, result
    tree = client.hub.controller(result['id']).cwd
    assert hgflow.current(tree)['node'] == hgflow.current(repo)['node']


def test_grouped_shares_have_distinct_registered_paths(client, repo):
    from freehand import checkout_guard, workbench
    data = proposal(client, action='worktree')
    for name in ('fix/login', 'feature/login'):
        code, made = submit(client, data | {'directory': name, 'branch': name})
        assert code == 200, made
        tree = client.hub.controller(made['id']).cwd
        assert tree == checkout_guard.worktree_base(repo, 'hg') / name
        assert hgflow.current(tree)['branch'] == name
        hgshares._removal_target(repo, tree, workbench.read_json(hgshares.registry(repo)), managed=True)


@pytest.mark.parametrize('action', ['branch', 'worktree'])
def test_draft_checks_pending_branch_in_another_share_at_creation(client, repo, action):
    data = proposal(client, action=action, directory='another', branch='feature/login')
    other = hgshares.bind(repo, dict(vcs='hg', mode='branch', branch='feature/login'), prefer_name=True)
    tree = client.hub.controller(other.name).cwd
    code, result = submit(client, data)
    assert code == 409 and 'Branch already exists' in result['error']
    assert hgflow.current(repo)['branch'] == 'default' and hgflow.current(tree)['new_branch']
    hg(tree, 'branch', '--clean')
    code, result = submit(client, data)
    assert code == 200, result
    assert hgflow.current(client.hub.controller(result['id']).cwd)['branch'] == 'feature/login'


def test_activate_local_bookmark_preserves_its_revision_and_branch(client, repo):
    hg(repo, 'bookmark', 'review')
    old = hgflow.current(repo)['node']
    hg(repo, 'bookmark', 'work')
    (repo / 'code').write_text('later')
    hg(repo, 'commit', '-m', 'advance work')
    before = hgflow.current(repo)
    data = proposal(client, action='activate', activateBookmark='review', bookmarkNode=old)
    assert submit(client, data | {'bookmarkNode': before['node']})[0] == 409
    assert hgflow.current(repo) == before
    code, result = submit(client, data)
    assert code == 200, result
    here = hgflow.current(repo)
    assert (here['branch'], here['bookmark'], here['node']) == ('default', 'review', old)
    assert hg(repo, 'log', '-r', 'work', '-T', '{node}') == before['node']
    assert client.hub.controller(result['id']).cwd == repo


def test_bookmark_activation_cannot_switch_named_branch(client, repo):
    hg(repo, 'branch', 'other')
    hg(repo, 'commit', '-m', 'new branch')
    hg(repo, 'bookmark', 'other-mark')
    node = hgflow.current(repo)['node']
    hg(repo, 'update', 'default')
    before = hgflow.current(repo)
    data = proposal(client, action='activate', activateBookmark='other-mark', bookmarkNode=node)
    assert submit(client, data)[0] == 409
    assert hgflow.current(repo) == before


@pytest.mark.parametrize('action', ['branch', 'worktree'])
def test_create_branch_and_bookmark_together(client, repo, action):
    hg(repo, 'bookmark', 'original')
    before = hgflow.current(repo)
    data = proposal(client, action=action, branch='feature/login', directory='feature/login', newBookmark='review/ui')
    assert submit(client, data | {'newBookmark': data['branch']})[0] >= 400
    if action == 'branch':
        assert submit(client, data | {'newBookmark': 'original'})[0] == 409
    assert hgflow.current(repo) == before and not hgshares.registry(repo).exists()
    code, result = submit(client, data)
    assert code == 200, result
    c = client.hub.controller(result['id'])
    here = hgflow.current(c.cwd)
    assert (here['branch'], here['bookmark'], here['node']) == ('feature/login', 'review/ui', before['node'])
    assert conversation_branch.assigned(c.dir, c.cwd) == 'feature/login'
    if action == 'worktree':
        assert c.cwd.parts[-2:] == ('feature', 'login') and hgflow.current(repo) == before
    else:
        assert c.cwd == repo and hg(repo, 'log', '-r', 'original', '-T', '{node}') == before['node']
