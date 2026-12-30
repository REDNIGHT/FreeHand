"""Mainline pushes use only local test remotes and the reviewed revision."""
from freehand import conversation_branch, hgremote, session
from freehand.vcs import hg
import test_merge_target as git_targets
import test_hg_merge_target as hg_targets
from test_workbench import create, git, post

project = git_targets.client
checkout = git_targets.checkout
client = hg_targets.client
repo = hg_targets.repo
task = hg_targets.task


def operation(client, c, state, action, **kwargs):
    return post(client, 'merge-target', c.dir.name, action=action, branch=state['branch'],
                destination=state.get('destination'), sourceId=state['sourceId'], expected_cwd=str(c.cwd), **kwargs)


def test_only_selected_git_branch_can_push(project, checkout):
    c, _ = checkout
    state = git_targets.status(project, c)
    assert state['sourceId'] == state['targetId'] and state['branch'] != state['target']
    assert operation(project, c, state, 'push-info')[0] == 409
    assert git_targets.submit(project, c, state, state['branch'])[0] == 200
    assert operation(project, c, state, 'push-info') == (200, {})
    conversation_branch.save(c.dir, c.cwd, 'other')
    assert operation(project, c, state, 'push-info')[0] == 409


def test_git_review_is_bound_to_commit_remote_and_branch(project, tmp_path):
    root, remote = project.hub.cwd, tmp_path / 'upstream.git'
    git_targets.repo(root, remote)
    c = project.hub.controller(create(project))
    git(root, 'branch', 'other')
    git_targets.commit(root, 'first')
    state = git_targets.status(project, c)
    code, plan = operation(project, c, state, 'push-info')
    assert code == 200 and plan['remote'] == 'origin/main' and plan['ahead'] == 1
    assert operation(project, c, state, 'push-preview', plan=plan)[0] == 400
    code, review = operation(project, c, state, 'push-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    git(root, 'remote', 'set-url', '--push', 'origin', str(tmp_path / 'changed'))
    assert operation(project, c, state, 'push', **args)[0] == 409
    git(root, 'remote', 'set-url', '--push', 'origin', str(remote))
    assert operation(project, c, state, 'push', **dict(args, confirm=False))[0] == 400
    assert operation(project, c, state, 'push', **dict(args, preview='new'))[0] == 409
    git_targets.commit(root, 'second')
    assert operation(project, c, state, 'push', **args)[0] == 409
    assert git(remote, 'rev-parse', 'main').strip() == review['preview']
    state = git_targets.status(project, c)
    code, checked = operation(project, c, state, 'push-preview', plan=plan, confirm=True)
    assert code == 200 and checked['total'] == 2
    (root / 'a.txt').write_text('uncommitted')
    assert operation(project, c, state, 'push', **dict(args, preview=checked['preview']))[0] == 200
    assert git(remote, 'rev-parse', 'main').strip() == state['sourceId']
    assert git(remote, 'branch', '--list', 'other') == ''
    assert (root / 'a.txt').read_text() == 'uncommitted'
    assert operation(project, c, state, 'push-preview', plan=plan, confirm=True)[1]['total'] == 0
    git(root, 'remote', 'remove', 'origin')
    assert operation(project, c, state, 'push', **args)[0] == 409


def test_git_remote_with_new_work_blocks_push(project, tmp_path):
    root, remote = project.hub.cwd, tmp_path / 'upstream.git'
    git_targets.repo(root, remote)
    c = project.hub.controller(create(project))
    git(tmp_path, 'clone', str(remote), 'second')
    git_targets.commit(tmp_path / 'second', 'other changes')
    git(tmp_path / 'second', 'push', 'origin', 'main')
    git_targets.commit(root, 'my changes')
    state = git_targets.status(project, c)
    plan = operation(project, c, state, 'push-info')[1]
    assert operation(project, c, state, 'push-preview', plan=plan, confirm=True)[0] == 409
    assert git(remote, 'show', 'main:a.txt') == 'other changes'


def test_hg_other_share_with_equal_tip_cannot_push(client, repo, task):
    c, _ = task
    state = hg_targets.info(client, c)
    assert state['sourceId'] == state['targetId'] and state['branch'] == state['target']
    assert operation(client, c, state, 'push-info')[0] == 409


def test_hg_push_excludes_other_heads(client, repo, tmp_path):
    remote = tmp_path / 'remote'
    hg(repo, 'init', str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    hg(repo, 'branch', 'other')
    hg_targets.edit(repo, 'other work')
    hg(repo, 'update', '-r', '0')
    hg(repo, 'bookmark', 'stable')
    hg_targets.edit(repo, 'on main')
    c = client.hub.controller(create(client))
    state = hg_targets.info(client, c)
    code, plan = operation(client, c, state, 'push-info')
    assert code == 200 and plan['remote'] == 'default'
    code, review = operation(client, c, state, 'push-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 2
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    assert operation(client, c, state, 'push', **dict(args, preview='stale'))[0] == 409
    assert operation(client, c, state, 'push', **args) == (200, {'total': 2})
    assert hg(remote, 'log', '-T', '{desc}\\n').splitlines() == ['on main', 'initial']
    assert hg(repo, 'log', '-r', '.', '-T', '{node}') == state['sourceId']
