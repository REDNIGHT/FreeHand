"""The composer only proposes a checkout. Creation must revalidate it before any writes."""
from freehand import conversation_branch, merge_target, session, workbench
from freehand.vcs import hg
from test_gitflow import client as git_client, repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, get, git

client = git_client
mercurial = hg_client
repo = hg_repo


def proposal(client, index=0, **options):
    root = client.hub.cwd
    code, listing = get(client, 'checkout-picker', folder=root, picker='draft')
    assert code == 200, listing
    row = listing['worktrees'][index]
    if listing['vcs'] == 'hg':
        code, refs = get(client, 'checkout-picker', folder=root, picker='hg-refs', root=listing['root'],
                         path=row['path'], identity=row['identity'])
        assert code == 200, refs
        row.update(refs)
    return dict(cwd=str(root), path=row['path'], expected=row['branch'], identity=row['identity'], node=row['node'],
                bookmark=row.get('bookmark'), vcs=listing['vcs'], action='use', target='',
                head=listing.get('heads', {}).get(options.get('branch'))) | options


def submit(client, data):
    return client.request('/api/sessions', {'cwd': client.hub.cwd.as_posix(), 'worktree': data})


def test_git_first_send(client):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'integration')
    git(root, 'branch', 'task')
    before = git(root, 'worktree', 'list')
    data = proposal(client, action='switch', branch='task', target='integration')
    assert before == git(root, 'worktree', 'list') and git(root, 'branch', '--show-current').strip() == 'main'
    code, result = submit(client, data)
    assert code == 200, result
    c = client.hub.controller(result['id'])
    assert c.cwd == root
    assert git(c.cwd, 'branch', '--show-current').strip() == 'task'
    assert merge_target.choices(c, c.cwd)['target'] == 'integration'
    assert not (c.dir / 'checkout-lock.json').exists()
    assert session.project_path(session.info(c.dir)) == str(root)


def test_protect_switch_and_target(client, tmp_path):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'topic')
    data = proposal(client, action='switch', branch='topic')
    (root / 'extra').touch()
    assert submit(client, data)[0] == 409
    (root / 'extra').unlink()
    assert submit(client, data | {'target': 'missing'})[0] == 409
    assert submit(client, data | {'cwd': str(tmp_path)})[0] == 409
    c = client.hub.controller(create(client))
    with c.session_lock():
        assert submit(client, data)[0] == 409
    git(root, 'worktree', 'add', str(tmp_path / 'other'), 'topic')
    assert submit(client, data)[0] == 409
    assert git(root, 'branch', '--show-current').strip() == 'main'


def test_reused_worktree_refuses_stale_identity_and_wrong_repo(client, tmp_path):
    root = client.hub.cwd
    git_repo(root)
    other = tmp_path / 'linked'
    git(root, 'worktree', 'add', '-b', 'task', str(other))
    data = proposal(client, 1)
    git(other, 'switch', '-c', 'new-task')
    code, made = submit(client, data)
    assert code == 200, made
    c = client.hub.controller(made['id'])
    assert c.cwd == other and conversation_branch.assigned(c.dir, other) == 'new-task'
    assert session.info(c.dir)['worktree']['branch'] == 'new-task'
    git(other, 'switch', 'task')
    other.rename(tmp_path / 'saved')
    other.mkdir()
    git_repo(other)
    assert submit(client, data)[0] == 409
    assert submit(client, proposal(client, 1))[0] == 409
    assert not workbench.same_repository(root, other)


def test_hg_update_only_on_send(mercurial, repo):
    hg(repo, 'bookmark', 'review')
    hg(repo, 'bookmark', 'work')
    data = proposal(mercurial, action='update', branch='review', isBookmark=True)
    data['head'] = data['node']
    assert data['bookmark'] == 'work'
    (repo / 'extra').touch()
    assert submit(mercurial, data)[0] == 409
    (repo / 'extra').unlink()
    assert submit(mercurial, data)[0] == 200
    assert proposal(mercurial)['bookmark'] == 'review'


def test_first_send_rejects_obsolete_creation_requests(client):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'other')
    parent = create(client)
    before = git(root, 'worktree', 'list')
    assert submit(client, {'branch': 'task'})[0] == 400
    for action in ('new', 'create', 'isolate'):
        branch = 'other' if action == 'isolate' else 'task'
        data = proposal(client, action=action, branch=branch)
        assert submit(client, data)[0] == 400
        if action == 'new':
            data['directory'] = 'task-01'
            assert client.request('/api/sessions', {'cwd': str(root), 'worktree': data, 'parent': parent})[0] == 400
    assert git(root, 'worktree', 'list') == before
    assert not git(root, 'branch', '--list', 'task')


def test_git_custom_directories_are_scoped(client):
    from test_workbench import post
    root = client.hub.cwd
    git_repo(root)
    sid = create(client)
    for directory in ('../escape', '.git', '/absolute'):
        assert post(client, 'git', sid, action='worktree-add', branch='topic', directory=directory)[0] == 400
    assert not git(root, 'branch', '--list', 'topic')


def test_use_follows_latest_commit_without_touching_busy_or_dirty_checkout(client):
    root = client.hub.cwd
    git_repo(root)
    data = proposal(client, target='main')
    git(root, 'commit', '--allow-empty', '-m', 'Peer change')
    (root / 'a.txt').write_text('unfinished')
    peer = client.hub.controller(create(client))
    with peer.session_lock():
        code, made = submit(client, data)
    assert code == 200, made
    c = client.hub.controller(made['id'])
    assert c.cwd == root and conversation_branch.assigned(c.dir, root) == 'main'
    assert (root / 'a.txt').read_text() == 'unfinished'
    assert git(root, 'rev-parse', 'HEAD').strip() != data['node']


def test_first_send_typed_branch_and_existing_branch_in_new_folder(client):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'review')
    data = proposal(client, action='branch', branch='feature')
    assert submit(client, data)[0] == 200
    assert git(root, 'branch', '--show-current').strip() == 'feature'
    data = proposal(client, action='worktree', directory='review-files', branch='review')
    assert submit(client, data | {'directory': '../escape'})[0] == 400
    code, result = submit(client, data)
    assert code == 200, result
    tree = client.hub.controller(result['id']).cwd
    assert tree.name == 'review-files' and git(tree, 'branch', '--show-current').strip() == 'review'
    assert git(root, 'branch', '--show-current').strip() == 'feature'


def test_child_rechecks_parent_before_creating(client):
    root = client.hub.cwd
    git_repo(root)
    parent = create(client)
    data = proposal(client, action='worktree', directory='project-01', branch='main-01', fromParent=True)
    git(root, 'commit', '--allow-empty', '-m', 'changed')
    code, _ = client.request('/api/sessions', {'cwd': str(root), 'parent': parent, 'worktree': data})
    assert code == 409 and not git(root, 'branch', '--list', 'main-01')
