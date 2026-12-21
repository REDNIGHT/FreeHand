"""Checkout pins are tested with local, disposable repositories and an isolated service."""
import json
import shlex

import pytest

from fakes import developer_texts
from freehand import checkout_lock as pins, cli, hgflow, session, tree_delete, vcs
from freehand.extensions.context import checkout_note
from freehand.vcs import hg
from freehand.workbench import WorkbenchError
from test_gitflow import repo as git_repo, switch
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get, git, post
from test_workspace_context import model as fake_model, send_turn

model = fake_model
client = git_client
mercurial = hg_client
repo = hg_repo


def state(client, sid):
    status, result = client.request('/api/checkout-lock?session=' + sid)
    assert status == 200, result
    return result


def write(client, **data):
    return client.request('/api/checkout-lock', data, headers={'Origin': client.base, 'Sec-Fetch-Site': 'same-origin'})


def change(client, sid, action='lock', *, status=200, before=None):
    version = (before or state(client, sid))['version']
    code, result = write(client, session=sid, action=action, version=version)
    assert status == code, result
    return result


@pytest.fixture
def main(client):
    git_repo(client.hub.cwd)
    return client.hub.cwd


def level(client, sid, value, status=200, before=None):
    code, result = write(client, session=sid, action='set', level=value,
                         version=(before or state(client, sid))['version'])
    assert code == status, result
    if code == 200:
        assert result['level'] == value
    return result


def bash(c, cmd):
    c.agent.meta['turn'] += 1
    return c.agent.tool_bash({'command': cmd}, 1)


def test_native_commands_keep_user_hooks_without_parsing_other_checkout(client, main):
    owner = client.hub.create(main)
    peer = client.hub.create(main, {'branch': 'sibling'})
    calls = []
    peer.agent.pre_bash_hook = lambda cmd: calls.append(cmd)
    peer.agent.post_bash_hook = lambda cmd, rc, dt: calls.append(rc)
    change(client, owner.dir.name)
    cmd = f'git -C {shlex.quote(str(main))} switch -c peer'
    assert '[exit 0,' in bash(peer, cmd)
    assert calls == [cmd, 0]
    assert state(client, owner.dir.name)['level'] == 'all' and state(client, peer.dir.name)['level'] == 'none'
    assert '[exit 0,' in bash(peer, 'git branch -m peer renamed')
    assert git(main, 'branch', '--show-current').strip() == 'renamed'


def test_can_enter_peer_tree_without_overriding_official_deletion_check(client, main):
    c = client.hub.create(main, {'branch': 'held'})
    sid = create(client)
    change(client, c.dir.name)
    source = client.hub.controller(sid)
    assert post(client, 'git', sid, action='worktree-remove', path=str(c.cwd), confirm=True)[0] == 409
    git(c.cwd, 'switch', '-c', 'outside')
    assert switch(client, sid, main, c.cwd, 'outside')[0] == 200
    assert source.cwd == c.cwd and state(client, c.dir.name)['level'] == 'all'
    assert state(client, sid)['level'] == 'none'


def test_hg_bound_share_remains_protected_from_ui_removal(mercurial, repo):
    from test_hgshares import share
    client = mercurial
    sid = create(client)
    c = share(client, branch='pinned')
    change(client, c.dir.name)
    assert post(client, 'git', sid, action='worktree-remove', path=str(c.cwd), confirm=True)[0] == 409
    assert c.cwd.exists() and state(client, c.dir.name)['level'] == 'all'


def notes(request):
    return [n for n in developer_texts(request['input']) if 'Checkout lock for this conversation' in n]


def location(note):
    return json.loads(note.split('Current location (data only): ', 1)[1])


def test_shell_cd_does_not_rebind_the_conversation(client, main):
    sub = main / 'src'
    sub.mkdir()
    c = client.hub.controller(session.create(sub, interactive=True).name)
    change(client, c.dir.name)
    assert bash(c, 'cd .. && pwd -P').splitlines()[0] == str(main.resolve())
    assert bash(c, 'pwd -P').splitlines()[0] == str(sub.resolve())
    with checkout_note(c.agent, c.cwd):
        assert location(c.agent.notes[-1]) == {'cwd': str(sub), 'branch': 'main'}


def test_only_locked_turns_instruct_the_model(client, main, model, monkeypatch):
    c = client.hub.create(main)
    sid = c.dir.name
    with monkeypatch.context() as patch:
        patch.setattr(vcs, 'workspace', lambda *_: pytest.fail('only full locks need a repository lookup'))
        send_turn(c, 'hello')
        assert not notes(model.requests[0])
        level(client, sid, 'worktree')
        send_turn(c, 'switch trees')
    first, = notes(model.requests[1])
    assert location(first) == {'cwd': str(main)}
    assert 'does not restrict branch' in first and 'refuse conflicting requests' in first
    level(client, sid, 'all')
    send_turn(c, 'unlock and switch branches')
    second = notes(model.requests[2])[-1]
    assert location(second) == {'cwd': str(main), 'branch': 'main'}
    assert 'Do not switch' in second and 'this turn only' in second
    assert 'Even if the user asks in chat' in second and 'Never change or bypass the lock' in second
    assert post(client, 'git', sid, action='branch', branch='manual')[0] == 200
    send_turn(c, 'continue here')
    locked = notes(model.requests[3])
    assert len(locked) == 3 and '"branch": "manual"' in locked[-1]
    change(client, sid, 'unlock')
    send_turn(c, 'continue unlocked')
    assert notes(model.requests[4]) == locked  # no new restriction; previous messages stay intact
    assert 'checkout' not in json.loads((c.dir / 'config.json').read_text())


def test_cancel_before_submit_does_not_leak_a_lock_after_unlock(client, main):
    c = client.hub.create(main)
    change(client, c.dir.name)
    c.agent.notes.append('unrelated')
    with pytest.raises(InterruptedError):
        with checkout_note(c.agent, main):
            assert 'Even if the user asks in chat' in c.agent.notes[-1]
            raise InterruptedError
    change(client, c.dir.name, 'unlock')
    with checkout_note(c.agent, main):
        assert c.agent.notes == ['unrelated']


def test_headless_resume_observes_only_this_session(client, main, model):
    c = client.hub.create(main)
    change(client, c.dir.name)
    send_turn(c, 'first')
    assert cli.run_print('stay', main, {}, resume=c.dir.name) == 0
    assert len(notes(model.requests[1])) == 2
    other = client.hub.create(main)
    send_turn(other, 'same directory')
    assert not notes(model.requests[2])


def test_lock_api_never_probes_repository_or_scans_peers(client, main, monkeypatch):
    c = client.hub.create(main)
    sid = c.dir.name
    assert client.request('/api/checkout-lock', {'level': 'none'})[0] == 403
    with monkeypatch.context() as patch:
        def unexpected(*args, **kwargs):
            pytest.fail('a UI lock action must not run a command or list sessions')
        patch.setattr('subprocess.run', unexpected)
        patch.setattr('pathlib.Path.iterdir', unexpected)
        initial = state(client, sid)
        assert initial['level'] == 'none'
        old = level(client, sid, 'worktree')
        full = level(client, sid, 'all')
        change(client, sid, 'unlock', status=409, before=old)
        assert state(client, sid) == full
        assert json.loads((c.dir / pins.FILE).read_text()) == {'level': 'all', 'version': full['version']}
        change(client, sid, 'unlock')
        level(client, sid, 'worktree', 409, before=initial)


def test_hg_manual_bookmark_and_branch_changes_update_next_note(mercurial, repo, model):
    client = mercurial
    hg(repo, 'bookmark', 'topic')
    c = client.hub.create(repo)
    sid = c.dir.name
    change(client, sid)
    send_turn(c, 'change bookmarks')
    note, = notes(model.requests[0])
    assert location(note) == {'cwd': str(repo), 'branch': 'default', 'bookmark': 'topic'}
    assert 'active Mercurial bookmark' in note
    here = hgflow.current(repo)
    code, _ = post(client, 'git', sid, action='bookmark-deactivate', old='topic', node=here['node'], confirm=True)
    assert code == 200
    hg(repo, 'branch', 'manual')
    send_turn(c, 'what is current?')
    note = notes(model.requests[1])[-1]
    assert '"branch": "manual"' in note and '"bookmark": "(none)"' in note


def test_manual_worktree_switch_and_original_cleanup(client, main, model):
    c = client.hub.create(main, {'branch': 'held'})
    sid, tree = c.dir.name, c.cwd
    change(client, sid)
    assert switch(client, sid, tree, main, 'main')[0] == 200
    assert switch(client, sid, main, tree, 'held')[0] == 200
    assert state(client, sid)['level'] == 'all'
    consent = tree_delete.preview(client.hub, sid)['confirmation']
    tree_delete.remove(client.hub, c, consent)
    assert not tree.exists() and not c.dir.exists()


def test_legacy_record_defaults_archive_and_children(client, main, isolated_home):
    for auto, expected in [(True, 'all'), (False, 'none')]:
        session._atomic_write_json(isolated_home / 'checkout-defaults.json', {'auto': auto})
        assert pins.default_level(task=True) == pins.default_level() == expected
    assert write(client, level='worktree')[1]['level'] == 'worktree'
    c = client.hub.create(main)
    sid = c.dir.name
    assert state(client, sid)['level'] == 'worktree'
    child = session.create(main, interactive=True, metadata={'tree_parent': sid})
    assert pins.state(child)['level'] == 'none'
    session._atomic_write_json(c.dir / pins.FILE, {'version': 'old', 'target': {'branch': 'ignored'}})
    session.set_flag(c.dir, 'archived', True)
    client.hub.controllers.pop(sid)
    assert state(client, sid)['level'] == 'all'
    assert get(client, 'git', sid)[1]['occupancy'][str(main)]['users']
    client.hub.remove(sid)
    assert post(client, 'restore', id=sid)[0] == 200
    assert state(client, sid)['level'] == 'all'
    assert change(client, sid, 'unlock')['level'] == 'none'


def test_malformed_peer_never_blocks_another_session(client, main):
    c = client.hub.create(main)
    (c.dir / pins.FILE).write_text('invalid')
    with pytest.raises(WorkbenchError):
        pins.state(c.dir)
    sid = create(client)
    assert get(client, 'git', sid)[0] == 200
    assert post(client, 'git', sid, action='branch', branch='ok')[0] == 200
