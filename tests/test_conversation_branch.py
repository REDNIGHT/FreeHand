"""The live checkout is not a substitute for the user's conversation-specific choice."""
import json

import pytest

from freehand import conversation_branch, session
from freehand.control_events import ControlError
from freehand.vcs import hg
from test_gitflow import linked, repo as git_repo, switch
from test_mercurial import client as hg_client, repo as source
from test_workbench import client as git_client, create, get, git, post
from test_workspace_context import model as fake_model, send_turn

client = git_client
mercurial = hg_client
repo = source
model = fake_model


def branches(client, sid):
    code, data = get(client, 'git-summary', sid, pr=0)
    assert code == 200, data
    return data.get('assigned_branch'), data['branch']


def test_independent_conversations_reopen_and_send(client, model):
    root = client.hub.cwd
    git_repo(root)
    sid, peer = create(client), create(client)
    assert post(client, 'git', peer, action='branch', branch='other')[0] == 200
    assert branches(client, peer) == ('other', 'other')
    assert branches(client, sid) == ('main', 'other')
    client.hub.controllers.pop(sid)
    assert branches(client, sid) == ('main', 'other')
    c = client.hub.controller(sid)
    for mode in ('steer', 'queue'):
        code, error = client.request(f'/api/sessions/{sid}/message', {'text': 'keep this', 'mode': mode})
        assert code == 409 and 'main' in error['error'] and 'other' in error['error']
    assert not c.busy and not c.waiting and not model.requests
    assert post(client, 'git', sid, action='switch', branch='missing')[0] != 200
    assert branches(client, sid) == ('main', 'other')
    assert post(client, 'git', sid, action='switch', branch='main')[0] == 200
    assert branches(client, peer) == ('other', 'main')
    send_turn(c, 'now send')
    assert len(model.requests) == 1


def test_missing_assignment_and_explicit_adoption(client):
    root = client.hub.cwd
    git_repo(root)
    folder = session.create(root, interactive=True)
    (folder / conversation_branch.FILE).unlink()
    git(root, 'switch', '-c', 'first')
    client.hub.controller(folder.name)
    git(root, 'branch', '-m', 'renamed')
    sid = folder.name
    assert branches(client, sid) == ('first', 'renamed')
    choice = {'action': 'use-current-branch', 'expected_cwd': str(root)}
    assert post(client, 'git', sid, **choice, assigned_branch='first', branch='first')[0] == 409
    assert post(client, 'git', sid, **choice, assigned_branch='old', branch='renamed')[0] == 409
    assert branches(client, sid) == ('first', 'renamed')
    (root / 'a.txt').write_text('keep')
    assert post(client, 'git', sid, **choice, assigned_branch='first', branch='renamed')[0] == 200
    assert branches(client, sid) == ('renamed', 'renamed')
    assert (root / 'a.txt').read_text() == 'keep'


@pytest.mark.parametrize('raw', ['{', '[]', '{}', '{"cwd":"elsewhere","branch":"other"}'])
def test_invalid_assignment_survives_reopen_summary_and_switches(client, raw):
    root, tree, sid = linked(client)
    path = client.hub.controllers.pop(sid).dir / conversation_branch.FILE
    path.write_text(raw)
    c = client.hub.controller(sid)
    code, data = get(client, 'git-summary', sid, pr=0)
    assert code == 200 and conversation_branch.FILE in data['branch_error']
    assert 'assigned_branch' not in data and c.cwd == root
    assert post(client, 'git', sid, action='branch', branch='other')[0] == 409
    assert git(root, 'branch', '--show-current').strip() == 'main'
    assert switch(client, sid, root, tree)[0] == 409
    assert c.cwd == root and path.read_text() == raw


def test_branch_and_mainline_share_one_checkout_file(client):
    root = client.hub.cwd
    git_repo(root)
    sid = create(client)
    folder = client.hub.controller(sid).dir
    assert post(client, 'merge-target', sid, action='select', expected_cwd=str(root),
                branch='main', target='main')[0] == 200
    assert post(client, 'git', sid, action='branch', branch='topic')[0] == 200
    assert json.loads((folder / 'worktree.json').read_text()) == {
        'cwd': str(root), 'branch': 'topic', 'merge': {'target': 'main'}}
    assert not (folder / 'checkout.json').exists()
    assert not (folder / 'conversation-branch.json').exists() and not (folder / 'merge-target.json').exists()
    client.hub.controllers.pop(sid)
    preview = client.hub.controller(sid).opening_state()['checkoutPreview']
    assert (preview['branch'], preview['target']) == ('topic', 'main')


@pytest.mark.parametrize('old', ['checkout.json', 'conversation-branch.json', 'merge-target.json'])
def test_old_checkout_files_are_reported_and_left_intact(client, old):
    root = client.hub.cwd
    git_repo(root)
    sid = create(client)
    folder = client.hub.controllers.pop(sid).dir
    path = folder / 'worktree.json'
    original = path.read_text()
    path.rename(folder / old)
    code, data = get(client, 'checkout-picker', sid, cwd=root, picker='targets', summary=1)
    assert code == 200 and old in data['branch_error'] and 'worktree.json' in data['branch_error']
    assert post(client, 'merge-target', sid, action='select', expected_cwd=str(root),
                branch='main', target='main')[0] == 409
    assert (folder / old).read_text() == original and not path.exists()


def test_verified_move_does_not_replace_a_peers_target_assignment(tmp_path):
    source, target = tmp_path / 'source', tmp_path / 'target'
    target.mkdir()
    git_repo(target)
    conversation_branch.save(tmp_path, target, 'chosen')
    conversation_branch.initialize(tmp_path, target, moved_from=source)
    assert conversation_branch.assigned(tmp_path, target) == 'chosen'


def test_detached_assignment_is_not_missing(tmp_path):
    conversation_branch.save(tmp_path, tmp_path, '')
    assert conversation_branch.assigned(tmp_path, tmp_path) == ''


def test_worktree_selection_replaces_assignment_only_after_success(client):
    root, tree, sid = linked(client)
    assert switch(client, sid, root, root / 'unregistered')[0] == 409
    assert branches(client, sid) == ('main', 'main')
    assert switch(client, sid, root, tree, 'stale')[0] == 200
    assert branches(client, sid) == ('feature/native', 'feature/native')
    git(tree, 'switch', '--detach')
    assert branches(client, sid) == ('feature/native', '')
    assert switch(client, sid, tree, root, 'main')[0] == 200
    assert branches(client, sid) == ('main', 'main')


def test_hg_bookmark_is_not_a_named_branch(mercurial, repo, model):
    sid = create(mercurial)
    hg(repo, 'bookmark', 'local')
    assert branches(mercurial, sid) == ('default', 'default')
    hg(repo, 'branch', 'pending')
    assert branches(mercurial, sid) == ('default', 'pending')
    assert mercurial.request(f'/api/sessions/{sid}/message', {'text': 'keep'})[0] == 409
    assert not model.requests
    assert post(mercurial, 'git', sid, action='use-current-branch', expected_cwd=str(repo),
                assigned_branch='default', branch='pending')[0] == 200
    assert branches(mercurial, sid) == ('pending', 'pending')


def test_queue_is_returned_if_previous_turn_changes_branch(client, monkeypatch):
    root = client.hub.cwd
    git_repo(root)
    c = client.hub.create(root)
    calls = []

    def turn(text, images):
        calls.append(text)
        git(root, 'switch', '-c', 'outside')
        return True

    monkeypatch.setattr(c, 'turn', turn)
    c.deferred.append(('keep queued', []))
    c.work('first', [])
    assert calls == ['first']
    assert any(event['type'] == 'returned' and event['texts'] == ['keep queued'] for event in c.buffer)
    assert any('outside' in event.get('problem', '') for event in c.buffer)


def test_blocked_steer_keeps_composer_order_and_command_spelling(client, monkeypatch):
    root = client.hub.cwd
    git_repo(root)
    c = client.hub.create(root)
    c.busy = True
    c.send('first', mode='queue')
    c.send('expanded', [('image.png', b'\x89PNG\r\n\x1a\nfirst')], display={'text': '/my-command'})
    c.send('last', mode='queue')

    def turn(text, images):
        git(root, 'switch', '-c', 'outside')
        return True

    monkeypatch.setattr(c, 'turn', turn)
    c.work('first turn', [])
    returned, = [event for event in c.buffer if event['type'] == 'returned']
    assert returned['texts'] == ['first', '/my-command', 'last']
    assert [i['name'] for i in returned['images']] == ['image.png']
    assert not c.agent.take_pending()


def test_repository_created_after_session_is_assigned_once(client):
    sid = create(client)
    git_repo(client.hub.cwd)
    assert branches(client, sid) == ('main', 'main')
    git(client.hub.cwd, 'switch', '-c', 'another')
    assert branches(client, sid) == ('main', 'another')


def test_stale_window_cannot_send_after_another_controller_moves(client, model):
    root, tree, sid = linked(client)
    stale = client.hub.controller(sid)
    client.hub.controllers.pop(sid)
    assert switch(client, sid, root, tree)[0] == 200
    with pytest.raises(ControlError, match='Working folder changed'):
        stale.send('not here')
    assert not stale.busy and not model.requests
