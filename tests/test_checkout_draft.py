"""The composer only proposes a checkout. Creation must revalidate it before any writes."""
import pytest

from freehand import checkout_guard, conversation_branch, merge_target, session, workbench
from freehand.vcs import hg
from test_gitflow import client as git_client, repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, get, git, post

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
    before = git(root, 'worktree', 'list')
    data = proposal(client, action='branch', branch='task', target='integration')
    assert before == git(root, 'worktree', 'list') and git(root, 'branch', '--show-current').strip() == 'main'
    git(root, 'commit', '--allow-empty', '-m', 'after opening draft')
    code, result = submit(client, data)
    assert code == 200, result
    c = client.hub.controller(result['id'])
    assert c.cwd == root
    assert git(c.cwd, 'branch', '--show-current').strip() == 'task'
    assert git(c.cwd, 'rev-parse', 'HEAD') == git(root, 'rev-parse', 'main')
    assert merge_target.choices(c, c.cwd)['target'] == 'integration'
    assert not (c.dir / 'checkout-lock.json').exists()
    assert session.project_path(session.info(c.dir)) == str(root)


def test_git_branch_creation_keeps_local_work(client):
    root = client.hub.cwd
    git_repo(root)
    data = proposal(client, action='branch', branch='task')
    (root / 'extra').write_text('untracked')
    (root / 'a.txt').write_text('edited')
    assert submit(client, data)[0] == 200
    assert git(root, 'branch', '--show-current').strip() == 'task'
    assert (root / 'extra').read_text() == 'untracked' and (root / 'a.txt').read_text() == 'edited'


def test_git_switch_keeps_local_work_and_refuses_ignored_overwrite(client):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'switch', '-c', 'topic')
    (root / 'new').write_text('from topic')
    git(root, 'add', 'new')
    git(root, 'commit', '-m', 'topic file')
    git(root, 'switch', 'main')
    sid = create(client)
    (root / '.gitignore').write_text('new\n')
    (root / 'new').write_text('local')
    (root / 'a.txt').write_text('edited')
    args = dict(action='switch', branch='topic', candidate=True)
    assert post(client, 'git', sid, **args)[0] in (400, 409)
    assert git(root, 'branch', '--show-current').strip() == 'main' and (root / 'new').read_text() == 'local'
    (root / 'new').unlink()
    assert post(client, 'git', sid, **args)[0] == 200
    assert (root / 'a.txt').read_text() == 'edited' and (root / 'new').read_text() == 'from topic'


def test_protect_branch_creation_and_target(client, tmp_path):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'topic')
    assert submit(client, proposal(client, action='switch', branch='topic'))[0] == 400
    data = proposal(client, action='branch', branch='task')
    assert submit(client, data | {'target': 'missing'})[0] == 409
    assert submit(client, data | {'cwd': str(tmp_path)})[0] == 409
    c = client.hub.controller(create(client))
    with c.session_lock():
        assert submit(client, data)[0] == 409
    git(root, 'worktree', 'add', '-b', 'task', str(tmp_path / 'other'))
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


def test_hg_cannot_switch_bookmark_on_send(mercurial, repo):
    hg(repo, 'bookmark', 'review')
    hg(repo, 'bookmark', 'work')
    data = proposal(mercurial, action='update', branch='review', isBookmark=True)
    data['head'] = data['node']
    assert data['bookmark'] == 'work'
    (repo / 'extra').touch()
    assert submit(mercurial, data)[0] == 409
    (repo / 'extra').unlink()
    assert submit(mercurial, data)[0] == 409
    assert proposal(mercurial)['bookmark'] == 'work'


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


def test_first_send_creates_branch_but_cannot_bind_existing_branch_to_new_folder(client):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'branch', 'review')
    data = proposal(client, action='branch', branch='feature')
    assert submit(client, data)[0] == 200
    assert git(root, 'branch', '--show-current').strip() == 'feature'
    data = proposal(client, action='worktree', directory='review-files', branch='review')
    assert submit(client, data | {'directory': '../escape'})[0] == 400
    assert submit(client, data)[0] == 409
    assert 'review-files' not in git(root, 'worktree', 'list')
    assert git(root, 'branch', '--show-current').strip() == 'feature'


@pytest.mark.parametrize('child_draft', [False, True])
def test_worktree_follows_latest_commit(client, child_draft):
    root = client.hub.cwd
    git_repo(root)
    parent = create(client) if child_draft else None
    data = proposal(client, action='worktree', directory='project-01', branch='main-01', fromParent=child_draft)
    (root / 'a.txt').write_text('committed')
    git(root, 'commit', '-am', 'parent advanced')
    tip = git(root, 'rev-parse', 'HEAD').strip()
    (root / 'a.txt').write_text('uncommitted')
    request = {'cwd': str(root), 'parent': parent}
    code, result = client.request('/api/sessions', {**request, 'worktree': data})
    assert code == 200, result
    child = client.hub.controller(result['id'])
    assert git(child.cwd, 'rev-parse', 'HEAD').strip() == session.info(child.dir)['worktree']['base'] == tip
    assert (child.cwd / 'a.txt').read_text() == 'committed'
    assert (root / 'a.txt').read_text() == 'uncommitted'


def test_child_rechecks_parent_before_creating(client):
    root = client.hub.cwd
    git_repo(root)
    parent = create(client)
    data = proposal(client, action='worktree', directory='project-01', branch='main-01', fromParent=True)
    git(root, 'switch', '-c', 'other')
    code, result = client.request('/api/sessions', {'cwd': str(root), 'parent': parent, 'worktree': data})
    assert code == 409 and 'Source branch changed' in result['error']
    assert not git(root, 'branch', '--list', 'main-01')


def test_child_suggestion_recognizes_same_directory_with_different_spelling(client):
    root = client.hub.cwd
    git_repo(root)
    folder = session.create(root, interactive=True, web=True, overrides={'workdir': str(root) + '/.'})
    code, data = get(client, 'worktree-snapshot', folder=root, parent=folder.name)
    assert code == 200 and data['child']['source']['path'] == str(root)
    child = data['child']
    tree = proposal(client, action='worktree', fromParent=True, directory=child['directory'], branch=child['branch'])
    code, result = client.request('/api/sessions', {'cwd': str(root), 'parent': folder.name, 'worktree': tree})
    assert code == 200, result


def test_grouped_worktrees_use_relative_paths_and_do_not_nest_checkouts(client):
    root = client.hub.cwd
    git_repo(root)
    base = checkout_guard.worktree_base(root, 'git')
    data = proposal(client, action='worktree', branch='test')
    for bad in ('../escape', 'team//login', 'team/../escape', 'team/.git/x', '/absolute', 'bad\\path'):
        assert submit(client, data | {'directory': bad})[0] == 400
    for name in ('login', 'fix/login', 'team/web/login', 'team/web/sidebar'):
        code, made = submit(client, data | {'directory': name, 'branch': name})
        assert code == 200, made
        tree = client.hub.controller(made['id']).cwd
        assert tree == base / name and git(tree, 'branch', '--show-current').strip() == name
    assert submit(client, data | {'directory': 'fix/login'})[0] == 409
    assert submit(client, data | {'directory': 'fix/login/nested'})[0] == 409
    assert not (base / 'fix/login/nested').exists()


def test_grouped_worktrees_reject_linked_parent(client, tmp_path):
    root = client.hub.cwd
    git_repo(root)
    base = checkout_guard.worktree_base(root, 'git')
    base.mkdir(parents=True, exist_ok=True)
    try:
        (base / 'linked').symlink_to(tmp_path, target_is_directory=True)
    except OSError as exc:
        pytest.skip(f'cannot create directory symlinks: {exc}')
    data = proposal(client, action='worktree', branch='test', directory='linked/outside')
    assert submit(client, data)[0] == 409
    assert not (tmp_path / 'outside').exists()
    assert not git(root, 'branch', '--list', 'test')
