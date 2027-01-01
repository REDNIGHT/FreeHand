"""Mainline transfers use only local test remotes and the reviewed revision."""
import json
import subprocess

import pytest

from fakes import developer_texts
from freehand import conversation_branch, hgremote, mainline_push, session
from freehand.control_events import ControlError
from freehand.extensions.history import history
from freehand.vcs import hg
import test_merge_target as git_targets
import test_hg_merge_target as hg_targets
from test_workbench import create, git, post

model = git_targets.model
project = git_targets.client
checkout = git_targets.checkout
client = hg_targets.client
repo = hg_targets.repo
task = hg_targets.task


def operation(client, c, state, action, **kwargs):
    return post(client, 'merge-target', c.dir.name, action=action, branch=state['branch'],
                noMainline=state['noMainline'], bookmark=state.get('bookmark'), destination=state.get('destination'),
                sourceId=state['sourceId'], expected_cwd=str(c.cwd), **kwargs)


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
    receipts = history(c.dir)
    assert [e['transfer']['status'] for e in receipts] == ['changed', 'changed', 'changed', 'ok', 'unchanged']
    pushed = {'action': 'push', 'local': 'main', 'remote': 'origin/main', 'status': 'ok', 'total': 2}
    assert receipts[-2]['transfer'] == pushed
    assert receipts[-1]['transfer'] == dict(pushed, status='unchanged', total=0)
    assert str(tmp_path) not in str(receipts) and c.asked_count() == 0
    note, = developer_texts(c.agent.items)
    assert '手动推送成功' in note and str(tmp_path) not in note
    event = json.loads(note.split('：', 1)[1])
    assert event == {'branch': 'main', 'bookmark': None, 'remote': 'origin/main', 'total': 2}
    git(root, 'remote', 'remove', 'origin')
    assert operation(project, c, state, 'push', **args)[0] == 409


@pytest.mark.parametrize('action', ['push', 'pull'])
def test_transfer_note_survives_reopen_without_starting_a_turn(project, tmp_path, model, action):
    root, remote = project.hub.cwd, tmp_path / 'origin.git'
    git_targets.repo(root, remote)
    c = project.hub.controller(create(project))
    assert c.turn('before transfer', [])
    c._wait_snapshot()
    if action == 'push':
        git_targets.commit(root, 'local change')
    else:
        git(tmp_path, 'clone', str(remote), 'peer')
        git_targets.commit(tmp_path / 'peer', 'remote change')
        git(tmp_path / 'peer', 'push', 'origin', 'main')
    state = git_targets.status(project, c)
    plan = operation(project, c, state, 'push-info')[1]
    args = dict(plan=plan, confirm=True)
    review = operation(project, c, state, action + '-preview', **args)[1]
    assert operation(project, c, state, action, preview=review['preview'], **args) == (200, {'total': 1})
    assert len(model.requests) == 1 and c.asked_count() == 1 and not c.busy
    note = developer_texts(c.agent.items)[-1]
    assert ('手动推送成功' if action == 'push' else '手动拉取成功') in note
    c.closed = True
    project.hub.controllers.pop(c.dir.name)
    resumed = project.hub.controller(c.dir.name)
    assert resumed.turn('continue', [])
    resumed._wait_snapshot()
    assert len(model.requests) == 2 and resumed.asked_count() == 2
    assert developer_texts(model.requests[-1]['input']).count(note) == 1
    assert sum(e['type'] == 'remote_result' for e in history(c.dir)) == 1


@pytest.fixture()
def diverged(project, tmp_path, monkeypatch):
    root, remote = project.hub.cwd, tmp_path / 'upstream.git'
    git_targets.repo(root, remote)
    git(tmp_path, 'clone', str(remote), 'peer')
    peer = tmp_path / 'peer'
    (peer / 'new.txt').write_text('remote change')
    git(peer, 'add', 'new.txt')
    git(peer, 'commit', '-m', 'remote change')
    git(peer, 'push', 'origin', 'main')
    git_targets.commit(root, 'local change')
    c = project.hub.controller(create(project))
    monkeypatch.setattr(c, 'send', lambda *_a, **_kw: pytest.fail('unexpected handoff'))
    state = git_targets.status(project, c)
    plan = operation(project, c, state, 'push-info')[1]
    code, review = operation(project, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1 and not history(c.dir)
    assert not (root / 'new.txt').exists() and git(root, 'rev-parse', 'HEAD').strip() == state['sourceId']
    return c, state, dict(plan=plan, preview=review['preview'], confirm=True)


def test_git_pull_merges_clean_divergence_without_push_or_ai(project, diverged, tmp_path):
    c, state, args = diverged
    git(c.cwd, 'config', 'branch.main.mergeOptions', '--squash --no-commit')
    assert operation(project, c, state, 'pull', **args) == (200, {'total': 1})
    assert git(c.cwd, 'rev-parse', 'HEAD^1', 'HEAD^2').split() == [state['sourceId'], args['preview']]
    assert git(c.cwd, 'branch', '--show-current').strip() == 'main'
    assert (c.cwd / 'a.txt').read_text() == 'local change' and (c.cwd / 'new.txt').read_text() == 'remote change'
    assert not git(c.cwd, 'status', '--porcelain') and not (c.cwd / '.git' / 'MERGE_HEAD').exists()
    assert git(tmp_path / 'upstream.git', 'rev-parse', 'main').strip() == args['preview']
    assert [e['transfer']['status'] for e in history(c.dir)] == ['ok']
    note, = developer_texts(c.agent.items)
    assert '手动拉取成功' in note and c.asked_count() == 0


@pytest.mark.parametrize('case', ['dirty', 'ignored', 'busy', 'branch', 'remote', 'hook'])
def test_diverged_pull_blocks_unsafe_or_failed_merge(project, diverged, tmp_path, monkeypatch, case):
    c, state, args = diverged
    root = c.cwd
    if case == 'dirty':
        (root / 'a.txt').write_text('keep')
        git(root, 'add', 'a.txt')
    elif case == 'ignored':
        (root / '.git' / 'info' / 'exclude').write_text('new.txt\n')
        (root / 'new.txt').write_text('keep')
    elif case == 'remote':
        git_targets.commit(tmp_path / 'peer', 'changed again')
        git(tmp_path / 'peer', 'push', 'origin', 'main')
    elif case == 'hook':
        hooks = tmp_path / 'hooks'
        hooks.mkdir()
        hook = hooks / 'commit-msg'
        hook.write_bytes(b'#!/bin/sh\nexit 1\n')
        hook.chmod(0o755)
        git(root, 'config', 'core.hooksPath', str(hooks))
    else:
        preview = mainline_push._merge_tree

        def change(*params):
            tree = preview(*params)
            if case == 'branch':
                git(root, 'switch', '-c', 'another')
            else:
                monkeypatch.setattr(c, 'busy', True)
            return tree

        monkeypatch.setattr(mainline_push, '_merge_tree', change)
    before = git(root, 'status', '--porcelain')
    assert operation(project, c, state, 'pull', **args)[0] == 409
    assert git(root, 'rev-parse', 'HEAD').strip() == state['sourceId']
    assert git(root, 'status', '--porcelain') == before and not (root / '.git' / 'MERGE_HEAD').exists()
    assert (root / 'a.txt').read_text() == ('keep' if case == 'dirty' else 'local change')
    if case == 'ignored':
        assert (root / 'new.txt').read_text() == 'keep'
    else:
        assert not (root / 'new.txt').exists()
    assert not c.agent.items


@pytest.mark.parametrize('code', [0, 1, 128, 129])
def test_merge_tree_error_or_invalid_output_never_merges(project, diverged, monkeypatch, code):
    c, state, args = diverged
    run = subprocess.run

    def fail_preview(command, **kwargs):
        if 'merge-tree' in command and state['sourceId'] in command:
            return subprocess.CompletedProcess(command, code, stdout=b'bad output\n', stderr=b'')
        return run(command, **kwargs)

    monkeypatch.setattr(subprocess, 'run', fail_preview)
    assert operation(project, c, state, 'pull', **args)[0] == 409
    assert git(c.cwd, 'rev-parse', 'HEAD').strip() == state['sourceId']
    assert not git(c.cwd, 'status', '--porcelain') and not c.agent.items
    assert [e['transfer']['status'] for e in history(c.dir)] == ['failed']


def test_git_remote_with_new_work_hands_off_once(project, tmp_path, monkeypatch):
    root, remote = project.hub.cwd, tmp_path / 'upstream.git'
    git_targets.repo(root, remote)
    c = project.hub.controller(create(project))
    git(tmp_path, 'clone', str(remote), 'second')
    git_targets.commit(tmp_path / 'second', 'other changes')
    git(tmp_path / 'second', 'push', 'origin', 'main')
    git_targets.commit(root, 'my changes')
    state = git_targets.status(project, c)
    plan = operation(project, c, state, 'push-info')[1]
    sent = []
    monkeypatch.setattr(c, 'send', lambda text, *, mode: sent.append((text, mode)) or 'queued')
    assert operation(project, c, state, 'push-preview', plan=plan, confirm=True) == (200, {'handoff': 'queued'})
    assert len(sent) == 1 and sent[0][1] == 'queue'
    assert 'origin/main' in sent[0][0] and '不要推送' in sent[0][0] and str(remote) not in sent[0][0]
    assert git(remote, 'show', 'main:a.txt') == 'other changes'
    code, preview = operation(project, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and preview['total'] == 1 and len(sent) == 1
    args = dict(plan=plan, confirm=True, preview=preview['preview'])
    # Even an aborted real merge would overwrite ORIG_HEAD. Conflicts must stop at merge-tree.
    git(root, 'update-ref', 'ORIG_HEAD', preview['preview'])
    assert operation(project, c, state, 'pull', **args) == (200, {'handoff': 'queued'})
    assert git(root, 'rev-parse', 'ORIG_HEAD').strip() == preview['preview']
    assert len(sent) == 2 and '拉取' in sent[-1][0] and (root / 'a.txt').read_text() == 'my changes'
    assert git(root, 'rev-parse', 'HEAD').strip() == state['sourceId']
    assert not git(root, 'status', '--porcelain') and not (root / '.git' / 'MERGE_HEAD').exists()
    (root / 'a.txt').write_text('unfinished')
    assert operation(project, c, state, 'pull', **args)[0] == 409
    assert len(sent) == 2 and (root / 'a.txt').read_text() == 'unfinished'
    assert history(c.dir)[-1]['transfer'] == {'action': 'pull', 'status': 'failed'}

    def unavailable(text, *, mode):
        raise ControlError('Cannot deliver this request')

    (root / 'a.txt').write_text('my changes')
    monkeypatch.setattr(c, 'send', unavailable)
    assert operation(project, c, state, 'push-preview', plan=plan, confirm=True)[1]['deliveryError']
    assert history(c.dir)[-1]['transfer'] == {'action': 'push', 'status': 'deliveryError', 'local': 'main',
                                              'remote': 'origin/main'}
    assert not c.agent.items


def test_hg_other_share_with_equal_tip_cannot_push(client, repo, task):
    c, _ = task
    state = hg_targets.info(client, c)
    assert state['sourceId'] == state['targetId'] and state['branch'] == state['target']
    assert operation(client, c, state, 'push-info')[0] == 409


def test_hg_push_leaves_matching_remote_bookmark_in_place(client, repo, tmp_path):
    hg(repo, 'bookmark', 'release')
    remote = tmp_path / 'remote'
    hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    before = hg(remote, 'bookmarks', '-Tjson')
    hg_targets.edit(repo, 'ready')
    c = client.hub.controller(create(client))
    state = hg_targets.info(client, c)
    plan = operation(client, c, state, 'push-info')[1]
    code, review = operation(client, c, state, 'push-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1 and hg(remote, 'bookmarks', '-Tjson') == before
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    assert operation(client, c, state, 'push', **args) == (200, {'total': 1})
    assert hg(remote, 'log', '-r', 'tip', '-T', '{node}') == state['sourceId']
    assert hg(remote, 'bookmarks', '-Tjson') == before
    assert hg(repo, 'log', '-r', 'release', '-T', '{node}') == state['sourceId']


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
    note, = developer_texts(c.agent.items)
    assert '手动推送成功' in note and json.loads(note.split('：', 1)[1])['bookmark'] == 'stable'
    assert hg(remote, 'log', '-T', '{desc}\\n').splitlines() == ['on main', 'initial']
    assert hg(repo, 'log', '-r', '.', '-T', '{node}') == state['sourceId']


def test_git_pull_rechecks_remote_and_never_updates_dirty_checkout(project, tmp_path, monkeypatch):
    root, remote = project.hub.cwd, tmp_path / 'remote.git'
    git_targets.repo(root, remote)
    git(tmp_path, 'clone', str(remote), 'peer')
    peer = tmp_path / 'peer'
    c = project.hub.controller(create(project))
    monkeypatch.setattr(c, 'send', lambda *_a, **_kw: pytest.fail('unexpected handoff'))
    state = git_targets.status(project, c)
    git_targets.commit(peer, 'first')
    git(peer, 'push', 'origin', 'main')
    git(root, 'fetch', 'origin')
    plan = operation(project, c, state, 'push-info')[1]
    assert plan['pullRemote'] == 'origin/main' and plan['behind'] == 1
    code, review = operation(project, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    assert operation(project, c, state, 'pull', **dict(args, confirm=False))[0] == 400
    git_targets.commit(peer, 'second')
    git(peer, 'push', 'origin', 'main')
    assert operation(project, c, state, 'pull', **args)[0] == 409
    code, review = operation(project, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 2
    args['preview'] = review['preview']
    (root / 'untracked').write_text('keep')
    assert operation(project, c, state, 'pull', **args)[0] == 409
    assert (root / 'untracked').read_text() == 'keep'
    (root / 'untracked').unlink()
    assert git(root, 'rev-parse', 'HEAD').strip() == state['sourceId']
    assert operation(project, c, state, 'pull', **args) == (200, {'total': 2})
    assert (root / 'a.txt').read_text() == 'second' and git(root, 'branch', '--show-current').strip() == 'main'
    assert git(root, 'rev-parse', 'HEAD').strip() == review['preview']
    assert git(root, 'rev-parse', 'HEAD') == git(peer, 'rev-parse', 'HEAD')
    assert git(root, 'rev-parse', 'origin/main') == git(root, 'rev-parse', 'HEAD')
    remote.rename(tmp_path / 'gone.git')
    assert operation(project, c, git_targets.status(project, c), 'pull-preview', plan=plan, confirm=True)[0] == 409


def test_hg_pull_updates_only_current_branch_and_bookmark(client, repo, tmp_path):
    remote = tmp_path / 'remote'
    hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    hg_targets.edit(repo, 'local sibling')
    hg(repo, 'update', '-r', '0')
    hg(repo, 'bookmark', 'private')
    hg(repo, 'bookmark', 'stable')
    hg(remote, 'bookmark', 'private')
    hg_targets.edit(remote, 'main update')
    hg(remote, 'branch', 'other')
    hg_targets.edit(remote, 'unrelated')
    c = client.hub.controller(create(client))
    state = hg_targets.info(client, c)
    plan = operation(client, c, state, 'push-info')[1]
    code, review = operation(client, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    assert operation(client, c, state, 'pull', **dict(args, preview='old'))[0] == 409
    assert (repo / 'code').read_text() == 'initial\n'
    assert operation(client, c, state, 'pull', **args) == (200, {'total': 1})
    note, = developer_texts(c.agent.items)
    assert '手动拉取成功' in note and json.loads(note.split('：', 1)[1])['bookmark'] == 'stable'
    assert (repo / 'code').read_text() == 'main update'
    assert hg(repo, 'log', '-r', 'wdir()', '-T', '{activebookmark}') == 'stable'
    assert hg(repo, 'log', '-r', 'private', '-T', '{rev}') == '0'
    assert 'other' not in hg(repo, 'branches')


def test_hg_divergence_on_push_and_pull_hands_off(client, repo, tmp_path, monkeypatch):
    remote = tmp_path / 'remote'
    hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    hg_targets.edit(repo, 'here')
    hg_targets.edit(remote, 'there')
    c = client.hub.controller(create(client))
    sent = []
    monkeypatch.setattr(c, 'send', lambda text, *, mode: sent.append((text, mode)) or 'started')
    state = hg_targets.info(client, c)
    plan = operation(client, c, state, 'push-info')[1]
    assert operation(client, c, state, 'push-preview', plan=plan, confirm=True) == (200, {'handoff': 'started'})
    assert len(sent) == 1 and '不要推送' in sent[0][0] and str(remote) not in sent[0][0]
    code, review = operation(client, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    assert operation(client, c, state, 'pull', **args) == (200, {'handoff': 'started'})
    assert len(sent) == 2 and '已拉取' in sent[-1][0] and sent[-1][1] == 'queue'
    assert (repo / 'code').read_text() == 'here' and (remote / 'code').read_text() == 'there'
    assert len(hg(repo, 'heads', '-T', '{node} ').split()) == 2


def test_pull_uses_upstream_not_publish_remote(project, tmp_path):
    root, remote = project.hub.cwd, tmp_path / 'upstream.git'
    git_targets.repo(root, remote)
    git(tmp_path, 'init', '--bare', 'fork.git')
    git(root, 'remote', 'add', 'fork', str(tmp_path / 'fork.git'))
    git(root, 'config', 'branch.main.pushRemote', 'fork')
    c = project.hub.controller(create(project))
    state = git_targets.status(project, c)
    plan = operation(project, c, state, 'push-info')[1]
    assert plan['pullRemote'] == 'origin/main' and plan['remote'] == 'fork/main'
    code, review = operation(project, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 0
    git(root, 'remote', 'set-url', 'origin', str(tmp_path / 'fork.git'))
    assert operation(project, c, state, 'pull-preview', plan=plan, confirm=True)[0] == 409


@pytest.mark.parametrize('known', [0, 1, 2])
def test_hg_pull_multiple_remote_heads_does_not_choose_one(client, repo, tmp_path, monkeypatch, known):
    remote = tmp_path / 'remote'
    hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    hg(repo, 'bookmark', 'local')
    before = hg(repo, 'bookmarks', '-Tjson')
    hg_targets.edit(remote, 'one')
    if known == 1:
        hg(repo, 'pull', str(remote))
    hg(remote, 'update', '-r', '0')
    hg_targets.edit(remote, 'two')
    if known == 2:
        hg(repo, 'pull', str(remote))
    heads = hg(remote, 'heads', '-T', '{node} ').split()
    c = client.hub.controller(create(client))
    sent = []
    monkeypatch.setattr(c, 'send', lambda text, *, mode: sent.append(text) or 'started')
    state = hg_targets.info(client, c)
    plan = operation(client, c, state, 'push-info')[1]
    code, review = operation(client, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == (1 if known == 1 else 2)
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    assert operation(client, c, state, 'pull', **args) == (200, {'handoff': 'started'})
    assert len(sent) == 1 and '多个分支头' in sent[0] and (repo / 'code').read_text() == 'initial\n'
    assert len(heads) == 2 and all(head in sent[0] for head in heads)
    assert hg(repo, 'bookmarks', '-Tjson') == before and hg(repo, 'log', '-r', '.', '-T', '{rev}') == '0'
    assert len(hg(repo, 'heads', '-T', '{node} ').split()) == 2


def test_no_mainline_git_transfer_uses_current_branch_only(project, checkout, tmp_path):
    c, sent = checkout
    remote = tmp_path / 'origin.git'
    git(tmp_path, 'init', '--bare', str(remote))
    git(c.cwd, 'remote', 'add', 'origin', str(remote))
    git_targets.commit(c.cwd, 'local feature')
    main = git(c.cwd, 'rev-parse', 'main')
    conversation_branch.save_merge(c.dir, {'target': ''})
    state = git_targets.status(project, c)
    code, plan = operation(project, c, state, 'push-info')
    assert code == 200 and plan['remote'] == plan['pullRemote'] == 'origin/feature/login'
    code, review = operation(project, c, state, 'push-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 2
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    conversation_branch.save_merge(c.dir, {'target': 'feature/login'})
    assert operation(project, c, state, 'push', **args)[0] == 409
    conversation_branch.save_merge(c.dir, {'target': ''})
    assert operation(project, c, state, 'push', **args)[0] == 200
    assert git(remote, 'rev-parse', 'feature/login').strip() == state['sourceId']
    assert git(remote, 'branch', '--list', 'main') == ''
    git(tmp_path, 'clone', '-b', 'feature/login', str(remote), 'peer')
    git_targets.commit(tmp_path / 'peer', 'peer feature')
    git(tmp_path / 'peer', 'push', 'origin', 'feature/login')
    code, preview = operation(project, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and preview['total'] == 1
    assert operation(project, c, state, 'pull', plan=plan, confirm=True, preview=preview['preview'])[0] == 200
    assert git(c.cwd, 'rev-parse', 'main') == main and (c.cwd / 'a.txt').read_text() == 'peer feature'
    assert git_targets.status(project, c)['noMainline'] and not sent
    conversation_branch.save_merge(c.dir, {'target': 'deleted'})
    stale = git_targets.status(project, c)
    assert not stale['noMainline'] and operation(project, c, stale, 'push-info')[0] == 409


def test_no_mainline_hg_requires_same_active_bookmark(client, repo, task, tmp_path):
    c, sent = task
    remote = tmp_path / 'upstream'
    hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    conversation_branch.save_merge(c.dir, {'hg': {}})
    hg_targets.edit(c.cwd, 'share work')
    state = hg_targets.info(client, c)
    code, plan = operation(client, c, state, 'push-info')
    assert code == 200 and state['noMainline'] and state['bookmark'] == 'topic'
    code, review = operation(client, c, state, 'push-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1
    args = dict(plan=plan, confirm=True, preview=review['preview'])
    hg(c.cwd, 'bookmark', 'other')
    assert operation(client, c, state, 'push', **args)[0] == 409
    hg(c.cwd, 'update', 'topic')
    assert operation(client, c, state, 'push', **args) == (200, {'total': 1})
    assert hg(remote, 'log', '-r', 'tip', '-T', '{node}') == state['sourceId']
    assert hg_targets.info(client, c)['noMainline'] and (repo / 'code').read_text() == 'initial\n' and not sent
    conversation_branch.save_merge(c.dir, {'hg': {}, 'hgRef': {'kind': 'bookmark', 'name': 'gone', 'path': str(repo)}})
    assert not hg_targets.info(client, c)['noMainline']


def test_menu_requires_a_choice_and_shows_only_safe_addresses(project, checkout):
    c, _ = checkout
    conversation_branch.save_merge(c.dir, {'target': ''})
    root = c.cwd
    state = git_targets.status(project, c)
    git(root, 'remote', 'add', 'origin', 'https://code.example.org/upstream/editor.git')
    code, single = operation(project, c, state, 'push-info')
    assert code == 200 and single['remoteName'] == 'origin' and single['repository'] == 'upstream/editor'
    git(root, 'remote', 'add', 'fork', 'git@code.example.org:team/editor.git')
    assert operation(project, c, state, 'push-info') == (200, {'chooseRemote': True})
    assert operation(project, c, state, 'push-preview', plan=single, confirm=True)[0] == 409
    git(root, 'config', 'remote.pushDefault', 'fork')
    git(root, 'config', 'branch.feature/login.remote', 'origin')
    git(root, 'config', 'branch.feature/login.merge', 'refs/heads/main')
    code, split = operation(project, c, state, 'push-info')
    assert code == 200 and split['remote'] == 'fork/feature/login' and split['pullRemote'] == 'origin/main'
    assert split['repository'] == 'team/editor'
    assert split['pullAddress'] == 'https://code.example.org/upstream/editor.git'
    git(root, 'remote', 'set-url', 'fork', 'https://reader@code.example.org:8443/team/editor.git?view=all#readme')
    plan = operation(project, c, state, 'push-info')[1]
    assert plan['pushAddress'] == 'https://code.example.org:8443/team/editor.git'
    assert 'reader' not in str(plan) and 'view=all' not in str(plan) and 'readme' not in str(plan)


def test_hg_remote_row_requires_default_for_multiple_paths(client, repo, tmp_path):
    c = client.hub.controller(create(client))
    state = hg_targets.info(client, c)
    for name in ('first', 'second'):
        target = tmp_path / name
        hg(repo, 'init', str(target))
        session.set_trust(target, True)
        hgremote.edit(repo, name, str(target), True)
    assert operation(client, c, state, 'push-info') == (200, {'chooseRemote': True})
    hgremote.edit(repo, 'default', str(tmp_path / 'first'), True)
    hgremote.edit(repo, 'default-push', str(tmp_path / 'second'), True)
    code, plan = operation(client, c, state, 'push-info')
    assert code == 200 and plan['remoteName'] == 'default-push' and plan['repository'] == 'second'
    assert plan['pullAddress'] == str(tmp_path / 'first')


def test_share_remote_wins_over_same_name_and_rechecks_before_transfer(client, repo, task, tmp_path):
    c, sent = task
    root = c.cwd
    conversation_branch.save_merge(c.dir, {'hg': {}})
    session.set_trust(root, True)
    primary, private = tmp_path / 'primary', tmp_path / 'private'
    for folder, target in [(repo, primary), (root, private)]:
        hg(repo, 'clone', str(repo), str(target))
        session.set_trust(target, True)
        hgremote.edit(folder, 'default', str(target), True)
    original = hg(primary, 'log', '-r', 'tip', '-T', '{node}')
    hg_targets.edit(root, 'share only')
    state = hg_targets.info(client, c)
    code, plan = operation(client, c, state, 'push-info')
    assert code == 200 and plan['url'] == plan['pullUrl'] == str(private)
    code, review = operation(client, c, state, 'push-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1
    args = dict(plan=plan, preview=review['preview'], confirm=True)
    hgremote.edit(root, 'default', str(private), False)
    assert operation(client, c, state, 'push', **args)[0] == 409
    assert operation(client, c, state, 'push-info')[1]['url'] == str(primary)
    hgremote.edit(root, 'default', str(private), True)
    assert operation(client, c, state, 'push', **args) == (200, {'total': 1})
    assert hg(private, 'log', '-r', 'tip', '-T', '{node}') == state['sourceId']
    hg(private, 'update', 'tip')
    hg_targets.edit(private, 'from private')
    code, review = operation(client, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and review['total'] == 1
    args['preview'] = review['preview']
    assert operation(client, c, state, 'pull', **args) == (200, {'total': 1})
    assert (root / 'code').read_text() == 'from private' and not sent
    assert (repo / 'code').read_text() == 'initial\n'
    assert hg(primary, 'log', '-r', 'tip', '-T', '{node}') == original


@pytest.mark.parametrize('panel', [False, True])
def test_hg_resume_downloaded_pull(client, repo, tmp_path, panel):
    remote = tmp_path / 'remote'
    (repo / '.hgignore').write_text('syntax: glob\nsettings.local\n')
    hg(repo, 'commit', '-Am', 'ignore')
    hg(repo, 'bookmark', 'stable')
    hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    (remote / 'settings.local').write_text('shared')
    hg(remote, 'add', 'settings.local')
    hg(remote, 'commit', '-m', 'settings')
    tip = hg(remote, 'log', '-r', '.', '-T', '{node}')
    c = client.hub.controller(create(client))
    conversation_branch.save_merge(c.dir, {'hg': {}})
    state = hg_targets.info(client, c)
    plan = operation(client, c, state, 'push-info')[1]
    before = hg(repo, 'bookmarks', '-Tjson')
    if panel:
        path = dict(name='default', url=str(remote), confirm=True)
        preview = post(client, 'git', c.dir.name, action='incoming', **path)[1]['preview']
        assert post(client, 'git', c.dir.name, action='pull', preview=preview, **path)[0] == 200
        assert not history(c.dir)
    else:
        (repo / 'settings.local').write_text('mine')
        review = operation(client, c, state, 'pull-preview', plan=plan, confirm=True)[1]
        assert review['total'] == 1 and not history(c.dir)
        assert operation(client, c, state, 'pull', plan=plan, preview=review['preview'], confirm=True)[0] == 400
        (repo / 'settings.local').rename(tmp_path / 'saved')
        assert (tmp_path / 'saved').read_text() == 'mine'
        assert [e['transfer'] for e in history(c.dir)] == [{'action': 'pull', 'status': 'failed'}]
    assert hg(repo, 'log', '-r', 'tip', '-T', '{node}') == tip and hg(repo, 'bookmarks', '-Tjson') == before
    state = hg_targets.info(client, c)
    assert state['sourceId'] != tip and state['bookmark'] == 'stable'
    code, retry = operation(client, c, state, 'pull-preview', plan=plan, confirm=True)
    assert code == 200 and retry['total'] == 1
    args = dict(plan=plan, preview=retry['preview'], confirm=True)
    assert operation(client, c, state, 'pull', **args) == (200, {'total': 1})
    state = hg_targets.info(client, c)
    assert state['sourceId'] == tip and state['bookmark'] == 'stable'
    assert (repo / 'settings.local').read_text() == 'shared'
    assert operation(client, c, state, 'pull-preview', plan=plan, confirm=True)[1]['total'] == 0
    statuses = [e['transfer']['status'] for e in history(c.dir)]
    assert statuses == (['ok', 'unchanged'] if panel else ['failed', 'ok', 'unchanged'])
    assert len(developer_texts(c.agent.items)) == 1


def test_hg_confirmed_native_push_failure_only_records_safe_status(client, repo, tmp_path):
    remote = tmp_path / 'remote'
    hg(repo, 'clone', str(repo), str(remote))
    session.set_trust(remote, True)
    hgremote.edit(repo, 'default', str(remote), True)
    hg_targets.edit(repo, 'publish')
    c = client.hub.controller(create(client))
    state = hg_targets.info(client, c)
    plan = operation(client, c, state, 'push-info')[1]
    preview = operation(client, c, state, 'push-preview', plan=plan, confirm=True)[1]['preview']
    remote.rename(tmp_path / 'original')
    hg(repo, 'init', str(remote))
    (remote / 'other').write_text('unrelated')
    hg(remote, 'commit', '-Am', 'unrelated')
    assert operation(client, c, state, 'push-preview', plan=plan, confirm=True)[0] == 400
    assert not history(c.dir)
    args = dict(plan=plan, confirm=True, preview=preview)
    assert operation(client, c, state, 'push', **args)[0] == 400
    assert [e['transfer'] for e in history(c.dir)] == [{'action': 'push', 'status': 'failed'}]
    remote.rename(tmp_path / 'unrelated')
    (tmp_path / 'original').rename(remote)
    assert operation(client, c, state, 'push', **args) == (200, {'total': 1})
    assert [e['transfer']['status'] for e in history(c.dir)] == ['failed', 'ok']
