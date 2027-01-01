"""Branch-scoped choices and address changes use only disposable repositories."""
import test_hg_merge_target as hg_targets
import test_merge_target as git_targets
from freehand import conversation_branch, gitflow, hgremote, hgshares, remote_choices, session
from test_mainline_push import operation
from test_workbench import create, get, git, post

project = git_targets.client
checkout = git_targets.checkout
client = hg_targets.client
repo = hg_targets.repo
task = hg_targets.task


def panel(client, c):
    code, result = get(client, 'git-summary', c.dir.name, cwd=c.cwd, tab='Remotes')
    assert code == 200, result
    return result['remotePanel']


def change(client, c, expected, name, direction='both', **extra):
    args = dict(expected_cwd=str(c.cwd), confirm=True, expected=expected, name=name, direction=direction)
    return post(client, 'git', c.dir.name, action='remote-select', **{**args, **extra})[0]


def git_remotes(root):
    git(root, 'remote', 'add', 'fork', 'https://code.example.org/team/Editor.git')
    git(root, 'remote', 'add', 'origin', 'https://code.example.org/upstream/Editor.git')


def test_select_and_split_git_remotes(project, checkout):
    c, sent = checkout
    root = c.cwd
    git_remotes(root)
    conversation_branch.save_merge(c.dir, {'target': ''})
    state = git_targets.status(project, c)
    initial = panel(project, c)
    assert not initial['push'] and not initial['pull']
    assert change(project, c, initial, 'fork', confirm=False) == 400
    assert change(project, c, initial, 'origin', 'pull') == 200
    partial = panel(project, c)
    assert partial['pull'] == 'origin' and not partial['push']
    plan = operation(project, c, state, 'push-info')[1]
    assert not plan['remote'] and plan['pullRemote'] == 'origin/feature/login'
    assert operation(project, c, state, 'push-preview', confirm=True, plan=plan)[0] == 409
    assert change(project, c, partial, 'fork') == 200
    assert change(project, c, initial, 'origin') == 409
    chosen = panel(project, c)
    assert chosen['push'] == chosen['pull'] == 'fork'
    assert change(project, c, chosen, 'origin', 'pull') == 200
    split = panel(project, c)
    assert split['push'] == 'fork' and split['pull'] == 'origin'
    assert gitflow.push_plan(root) == ('feature/login', 'fork', 'feature/login', False)
    assert gitflow.summary(root, pr=False)['push_to'] == 'fork/feature/login'
    plan = operation(project, c, state, 'push-info')[1]
    assert plan['remote'] == 'fork/feature/login' and plan['pullRemote'] == 'origin/feature/login'
    assert change(project, c, split, 'origin', 'push') == 200
    assert panel(project, c)['push'] == 'origin'
    assert git(root, 'branch', '--show-current').strip() == 'feature/login'
    assert not git(root, 'branch', '-r') and not sent
    assert not remote_choices.panel(root, 'main')['push']


def check_conversation_rejects_management(client, c):
    expected = panel(client, c)
    for action in ('remote-add', 'remote-edit', 'remote-remove'):
        name = 'other' if action == 'remote-add' else 'fork'
        code, _ = post(client, 'git', c.dir.name, action=action, confirm=True, name=name, mainPaths=True,
                       expected=expected, expected_cwd=str(c.cwd), url='https://example.invalid/new')
        assert code == 409
    assert panel(client, c) == expected


def test_git_remote_edit_only_reviewed_safe_address(project):
    root = project.hub.cwd
    git_targets.repo(root)
    c = git_targets.worktree_controller(project, 'topic')
    git_remotes(root)
    check_conversation_rejects_management(project, c)

    def edit(expected, name, url):
        return post(project, 'git', action='remote-edit', confirm=True, name=name, url=url, expected=expected,
                    folder=str(root), expected_cwd=str(root))[0]

    initial = get(project, 'project-remotes', folder=root)[1]['remotePanel']
    assert edit(initial, 'fork', 'https://reader@code.example.org/team/Project') == 400
    new = 'https://code.example.org/team/Project'
    assert edit(initial, 'fork', new) == 200
    assert git(c.cwd, 'remote', 'get-url', 'fork').strip() == new
    assert edit(initial, 'fork', new) == 409
    git(c.cwd, 'remote', 'set-url', 'origin', 'https://reader@code.example.org/project?view=all')
    current = get(project, 'project-remotes', folder=root)[1]['remotePanel']
    assert 'reader' not in str(current) and 'view=all' not in str(current)
    assert edit(current, 'origin', new) == 409


def hg_remotes(repo, tmp_path):
    for name in ('fork', 'origin'):
        dest = tmp_path / name
        hg_targets.hg(repo, 'init', str(dest))
        session.set_trust(dest, True)
        hgremote.edit(repo, name, str(dest), True)


def test_hg_choices_apply_to_mainline_without_changing_native_paths(client, repo, task, tmp_path):
    c, sent = task
    hg_remotes(repo, tmp_path)
    conversation_branch.save_merge(c.dir, {'hg': {}})
    original = (repo / '.hg/hgrc').read_text()
    initial = panel(client, c)
    assert not initial['push'] and not initial['pull']
    assert change(client, c, initial, 'fork', 'push') == 200
    partial = panel(client, c)
    assert partial['push'] == 'fork' and not partial['pull']
    plan = operation(client, c, hg_targets.info(client, c), 'push-info')[1]
    assert plan['remote'] == 'fork' and not plan['pullRemote']
    assert change(client, c, partial, 'fork') == 200
    assert change(client, c, panel(client, c), 'origin', 'pull') == 200
    split = panel(client, c)
    assert split['push'] == 'fork' and split['pull'] == 'origin'
    state = hg_targets.info(client, c)
    plan = operation(client, c, state, 'push-info')[1]
    assert plan['remote'] == 'fork' and plan['pullRemote'] == 'origin'
    assert not sent and (repo / '.hg/hgrc').read_text() == original
    check_conversation_rejects_management(client, c)
    info = get(client, 'project-remotes', folder=repo)[1]['remotePanel']
    edit = dict(folder=str(repo), expected_cwd=str(repo), expected=info,
                name='fork', action='remote-edit', confirm=True)
    assert post(client, 'git', url='ssh://host.example.org/other', **edit)[0] == 200
    assert post(client, 'git', url='ssh://host.example.org/again', **edit)[0] == 409
    assert panel(client, c)['items'][0]['url'] == 'ssh://host.example.org/other'


def test_project_remotes_manage_addresses_only(project, tmp_path):
    root = project.hub.cwd
    git_targets.repo(root)
    git_remotes(root)
    folder = str(root)
    assert get(project, 'project-remotes', folder=str(tmp_path))[0] == 404
    status, data = get(project, 'project-remotes', folder=folder)
    assert status == 200 and set(data['remotePanel']) == {'items'}
    args = dict(folder=folder, expected_cwd=folder, confirm=True, expected=data['remotePanel'],
                name='fork', direction='both')
    assert post(project, 'git', action='remote-select', **args)[0] == 409
    assert post(project, 'git', action='push', **args)[0] == 409
    assert post(project, 'git', action='pull', mainPaths=True, **args)[0] == 409
    args.update(action='remote-edit', url='https://code.example.org/team/New')
    assert post(project, 'git', **dict(args, expected_cwd=str(tmp_path)))[0] == 403
    session.set_trust(root, False)
    assert post(project, 'git', **args)[0] == 403
    session.set_trust(root, True)
    git(root, 'switch', '-c', 'changed')
    assert get(project, 'project-remotes', folder=folder)[1] == data
    assert post(project, 'git', **args)[0] == 200
    assert post(project, 'git', **args)[0] == 409


def test_hg_project_remotes_skip_branch_and_reject_transfers(client, repo, tmp_path, monkeypatch):
    hg_remotes(repo, tmp_path)
    def unexpected_branch_read(_):
        raise AssertionError('The project list does not depend on a branch')

    monkeypatch.setattr(remote_choices.hgflow, 'current', unexpected_branch_read)
    code, data = get(client, 'project-remotes', folder=str(repo))
    assert code == 200 and set(data['remotePanel']) == {'items'} and 'bookmark' not in data
    args = dict(folder=str(repo), expected_cwd=str(repo), mainPaths=True, confirm=True,
                name='fork', expected=data['remotePanel'])
    for action in ('remote-select', 'incoming', 'outgoing', 'push', 'pull'):
        assert post(client, 'git', action=action, **args)[0] == 409
    assert post(client, 'git', action='remote-edit', url='ssh://host.example.org/new', **args)[0] == 200


def test_hg_share_panel_scopes_choices_and_rejects_stale_addresses(client, repo, task, tmp_path):
    c, _ = task
    root = c.cwd
    main, private = tmp_path / 'primary', tmp_path / 'personal'
    for path in (main, private):
        hg_targets.hg(repo, 'init', str(path))
        session.set_trust(path, True)
    hgremote.edit(repo, 'default', str(main), True)
    primary = panel(client, c)
    assert primary['items'][0]['url'] == str(main)
    hgremote.edit(root, 'default', str(private), True)
    assert get(client, 'git-summary', c.dir.name, cwd=root, tab='Remotes')[0] == 403
    session.set_trust(root, True)
    own = panel(client, c)
    assert own['items'][0]['url'] == str(private)
    assert change(client, c, primary, 'default') == 409
    args = dict(action='outgoing', name='default', expected_cwd=str(root), confirm=True)
    assert post(client, 'git', c.dir.name, url=str(main), mainPaths=True, **args)[0] == 409
    assert post(client, 'git', c.dir.name, url=str(private), **args)[1]['total'] == 1
    hgremote.edit(root, 'personal', str(private), True)
    assert change(client, c, panel(client, c), 'personal') == 200
    assert panel(client, c)['push'] == 'personal'
    assert remote_choices.panel(repo, 'default', main=repo)['push'] == 'default'
    assert get(client, 'project-remotes', folder=repo)[1]['remotePanel']['items'][0]['url'] == str(main)
    (root / '.hg/hgrc').write_text('[paths]\ndefault = invalid-relative-address\n')
    assert not panel(client, c)['items']


def test_git_remote_remove_rechecks_version_and_invalidates_partial_choice(project, tmp_path):
    root = project.hub.cwd
    git_targets.repo(root)
    c = project.hub.controller(create(project))
    for name in ('alpha', 'beta'):
        git(root, 'remote', 'add', name, str(tmp_path / name))
    args = dict(folder=str(root), expected_cwd=str(root), action='remote-remove', name='alpha', confirm=True)
    for direction in ('push', 'pull'):
        assert change(project, c, panel(project, c), 'alpha', direction) == 200
        initial = get(project, 'project-remotes', folder=root)[1]['remotePanel']
        git(root, 'remote', 'set-url', 'alpha', str(tmp_path / direction))
        assert post(project, 'git', expected=initial, **args)[0] == 409
        current = get(project, 'project-remotes', folder=root)[1]['remotePanel']
        assert post(project, 'git', expected=current, **args)[0] == 200
        choices = panel(project, c)
        assert choices['push'] == choices['pull'] == ''
        state = git_targets.status(project, c)
        assert operation(project, c, state, 'push-info') == (200, {'chooseRemote': True})
        git(root, 'remote', 'add', 'alpha', str(tmp_path / 'alpha'))
        assert operation(project, c, state, 'push-info') == (200, {'chooseRemote': True})


def test_hg_unreadable_choices_never_default_or_overwrite_other_branches(client, repo, tmp_path, monkeypatch):
    c = client.hub.controller(create(client))
    hg_remotes(repo, tmp_path)
    assert change(client, c, panel(client, c), 'fork') == 200
    before = panel(client, c)
    state = hg_targets.info(client, c)
    path = remote_choices._hg_settings(repo)
    prefs = remote_choices._hg_preferences(path)
    prefs['other'] = {'push': 'origin', 'pull': 'fork'}
    session._atomic_write_json(path, prefs)
    original = path.read_bytes()
    for damaged in (original.rstrip()[:-1], b'[]', b'{"other":{"push":1,"pull":"fork"}}', b'\xff'):
        path.write_bytes(damaged)
        code, error = get(client, 'git-summary', c.dir.name, cwd=repo, tab='Remotes')
        assert code == 409 and path.name in str(error)
        assert operation(client, c, state, 'push-info')[0] == 409
        assert change(client, c, before, 'origin') == 409
        assert path.read_bytes() == damaged
    path.write_bytes(original)
    assert panel(client, c) == before
    read = hgshares.osutil.read_text
    reads = 0

    def deny_save(file):
        nonlocal reads
        if file == path:
            reads += 1
            if reads == 2:
                raise PermissionError
        return read(file)

    with monkeypatch.context() as patch:
        patch.setattr(hgshares.osutil, 'read_text', deny_save)
        assert change(client, c, before, 'origin') == 409
    assert path.read_bytes() == original
    assert change(client, c, before, 'origin') == 200
    assert remote_choices._hg_preferences(path)['other'] == prefs['other']
