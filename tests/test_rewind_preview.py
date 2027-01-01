"""The confirmation previews only the files that the existing ownership-checked rewind can restore."""
import threading
import time

import pytest

from fakes import transcript
from freehand import session
from test_server import project as project_fixture

project = project_fixture


def conversation(client):
    session.set_trust(client.hub.cwd, True)
    sid = client.request('/api/sessions', {})[1]['id']
    return client.hub.controller(sid)


def message(c, text):
    sent = time.time()
    commit = c.snaps.checkpoint(text)
    c.save_messages([*c.messages(), {'text': text, 'commit': commit, 'items': len(c.agent.items), 'time': sent}])
    c.agent.items.append(c.agent.provider.user([{'type': 'input_text', 'text': text}]))
    c.agent.journal('user', text=text)
    c.agent.save_transcript()
    c.mine()  # Fixture setup is not an external edit that should redraw the page during a click.
    return commit


def finish(c, commit):
    c.snaps.finish(commit, c.snaps.diff(commit, max_chars=0)['to'])


def preview(client, c, n=0):
    status, data = client.request(f'/api/sessions/{c.dir.name}/rewind-preview?n={n}')
    assert status == 200, data
    return data


def test_branch_and_rewind_use_the_active_history_and_restore_the_displayed_command(project):
    c = conversation(project)
    first = {'role': 'user', 'content': 'first'}
    c.agent.items = [first, {'role': 'user', 'content': 'expanded command'}]
    c.agent.journal('user', text='first')
    c.agent.journal('user', text='expanded command', display={'text': '/plan'})
    c.agent.save_transcript()
    # A disk edit is not part of the active conversation until the Agent loads it.
    session._atomic_write_json(c.dir / 'transcript.json', {'items': [first]})
    branch = c.branch(0)
    assert session.info(branch)['tree_parent'] == c.dir.name
    assert transcript(branch) == [first]
    assert c.rewind(1, 'conversation')['text'] == '/plan'
    assert transcript(c.dir) == [first]


def test_preview_lists_owned_files_and_counts_without_changing_anything(project):
    c = conversation(project)
    (c.cwd / 'notes.md').write_text('keep\nold\n')
    (c.cwd / 'removed.py').write_text('restore me\n')
    (c.cwd / 'personal.txt').write_text('before\n')
    commit = message(c, 'Revise the files')
    (c.cwd / 'notes.md').write_text('keep\nnew\n')
    (c.cwd / 'removed.py').unlink()
    (c.cwd / 'new.py').write_text('created\n')
    finish(c, commit)
    (c.cwd / 'personal.txt').write_text('my later edit\n')
    before = {path.name: path.read_bytes() for path in c.cwd.iterdir() if path.is_file()}
    checkpoints, items = c.snaps.entries(), list(c.agent.items)
    data = preview(project, c)
    files = {f['path']: f for f in data['files']}
    assert set(files) == {'notes.md', 'removed.py', 'new.py'}
    assert (files['notes.md']['added'], files['notes.md']['deleted']) == (1, 1)
    assert files['new.py']['status'] == 'A' and files['removed.py']['status'] == 'D'
    assert {path.name: path.read_bytes() for path in c.cwd.iterdir() if path.is_file()} == before
    assert c.snaps.entries() == checkpoints and c.agent.items == items
    status, data = project.request(f'/api/sessions/{c.dir.name}/rewind', {'n': 0, 'what': 'both'})
    assert status == 200 and data['files'] == 3
    assert (c.cwd / 'notes.md').read_text() == 'keep\nold\n'
    assert (c.cwd / 'removed.py').read_text() == 'restore me\n'
    assert not (c.cwd / 'new.py').exists()
    assert (c.cwd / 'personal.txt').read_text() == 'my later edit\n'


def test_preview_uses_the_selected_message_not_just_the_latest_turn(project):
    c = conversation(project)
    first = message(c, 'First')
    (c.cwd / 'first.txt').write_text('first\n')
    finish(c, first)
    second = message(c, 'Second')
    (c.cwd / 'second.txt').write_text('second\n')
    finish(c, second)
    assert {f['path'] for f in preview(project, c, 0)['files']} == {'first.txt', 'second.txt'}
    assert {f['path'] for f in preview(project, c, 1)['files']} == {'second.txt'}
    assert project.request(f'/api/sessions/{c.dir.name}/rewind-preview?n=2')[0] == 409


@pytest.mark.parametrize("separator", ["\u2028", "\u2029", "\x85", "\n"])
def test_rewind_matches_preview_when_a_message_contains_a_line_separator(project, separator):
    c = conversation(project)
    text = "First" + separator + "question"
    first = message(c, text)
    (c.cwd / "first.txt").write_text("one")
    finish(c, first)
    second = message(c, "Second")
    (c.cwd / "second.txt").write_text("two")
    finish(c, second)

    expected = {"first.txt", "second.txt"}
    assert {f["path"] for f in preview(project, c, 0)["files"]} == expected
    status, data = project.request(f"/api/sessions/{c.dir.name}/rewind", {"n": 0, "what": "both"})
    assert status == 200
    assert data["text"] == text
    assert data["files"] == len(expected)
    assert all(not (c.cwd / name).exists() for name in expected)
    assert c.asked_count() == len(c.asked()) == 0


def test_preview_conflict_still_allows_conversation_only(project):
    c = conversation(project)
    commit = message(c, 'Change a file')
    (c.cwd / 'changed.txt').write_text('model edit\n')
    finish(c, commit)
    (c.cwd / 'changed.txt').write_text('my later edit\n')
    data = preview(project, c)
    assert [(f['path'], f['conflict']) for f in data['files']] == [('changed.txt', True)] and not data.get('off')
    status, _ = project.request(f'/api/sessions/{c.dir.name}/rewind', {'n': 0, 'what': 'conversation'})
    assert status == 200
    assert (c.cwd / 'changed.txt').read_text() == 'my later edit\n'


def test_a_conflict_stops_the_rewind_until_forced_and_the_change_can_be_put_back(project):
    c = conversation(project)
    (c.cwd / 'changed.txt').write_text('start\n')
    message(c, 'Before')
    commit = message(c, 'Change a file')
    (c.cwd / 'changed.txt').write_text('model edit\n')
    finish(c, commit)
    (c.cwd / 'changed.txt').write_text('my later edit\n')
    at = f'/api/sessions/{c.dir.name}'
    status, data = project.request(at + '/rewind', {'n': 1, 'what': 'code'})
    assert status == 409 and 'changed after the agent edited it' in data['error']
    assert (c.cwd / 'changed.txt').read_text() == 'my later edit\n'
    assert project.request(at + '/put-back', {})[0] == 409
    status, data = project.request(at + '/rewind', {'n': 1, 'what': 'code', 'force': True})
    assert status == 200 and data['overwritten'] == ['changed.txt']
    assert (c.cwd / 'changed.txt').read_text() == 'start\n'
    status, data = project.request(at + '/put-back', {})
    assert status == 200 and [f['path'] for f in data['files']] == ['changed.txt']
    assert (c.cwd / 'changed.txt').read_text() == 'my later edit\n'
    assert 'put back their own changes to these files: changed.txt' in c.agent.notes[-1]


def test_preview_reports_missing_unfinished_and_busy_checkpoints(project):
    c = conversation(project)
    commit = message(c, 'Change a file')
    (c.cwd / 'changed.txt').write_text('edit\n')
    assert 'no recorded turn end' in preview(project, c)['off']
    c._last_snap = threading.Event()
    assert 'still being saved' in preview(project, c)['off']
    c._last_snap.set()
    finish(c, commit)
    other = conversation(project)
    other.busy = True
    try:
        data = preview(project, c)
        assert data['files'] == [] and 'Another conversation' in data['off']
    finally:
        other.busy = False
    c.save_messages([])
    assert 'No saved file checkpoint' in preview(project, c)['off']


def test_a_checkpoint_dropped_by_undo_is_not_offered_for_rewind(project):
    c = conversation(project)
    commit = message(c, 'Change a file')
    (c.cwd / 'changed.txt').write_text('agent edit\n')
    finish(c, commit)
    at = f'/api/sessions/{c.dir.name}'
    assert project.request(at + '/undo', {'commit': commit})[0] == 200
    (c.cwd / 'changed.txt').write_text('later edit\n')
    data = project.request(at + '/rewind-preview?n=0')[1]
    assert data['files'] == [] and 'No saved file checkpoint' in data['off']
    assert project.request(at + '/rewind', {'n': 0, 'what': 'code'})[0] == 409
    assert (c.cwd / 'changed.txt').read_text() == 'later edit\n'


def test_conversation_only_never_waits_scans_or_adds_a_model_note(project, monkeypatch):
    c = conversation(project)
    first = message(c, 'First')
    c.snaps.finish(first, first)
    commit = message(c, 'Withdraw this')
    path = c.cwd / 'kept.txt'
    path.write_text('mine')
    finish(c, commit)
    notes = list(c.agent.notes)
    calls = []
    monkeypatch.setattr(c, '_wait_snapshot', lambda: calls.append('wait'))
    stage = c.snaps._stage

    def record(**kwargs):
        calls.append('scan')
        return stage(**kwargs)

    monkeypatch.setattr(c.snaps, '_stage', record)
    assert c.rewind(1, 'conversation')['text'] == 'Withdraw this'
    assert calls == []
    assert c.agent.notes == notes and path.read_text() == 'mine'
    assert [r['text'] for r in c.messages()] == ['First']


def test_empty_preview_does_not_capture_the_workspace(project, monkeypatch):
    c = conversation(project)
    text = message(c, 'Text only')
    c.snaps.finish(text, text)
    read_only = message(c, 'Read only')
    finish(c, read_only)
    (c.cwd / 'external.txt').write_text('other work')
    monkeypatch.setattr(c.snaps, '_stage', lambda **kw: pytest.fail('unnecessary snapshot'))
    assert c.rewind_preview(1) == {'files': []}
    assert c.rewind_preview(0) == {'files': []}


def test_rewind_only_captures_owned_paths_and_rechecks_conflicts(project, monkeypatch):
    c = conversation(project)
    commit = message(c, 'Edit a file')
    path = c.cwd / 'task[1].txt'
    path.write_text('agent')
    finish(c, commit)
    other = c.cwd / 'task1.txt'
    other.write_text('unrelated')
    copied = []
    git = c.snaps._git

    def record(*args, **kwargs):
        if 'add' in args:
            copied.extend(kwargs['stdin'].split('\0'))
        return git(*args, **kwargs)

    monkeypatch.setattr(c.snaps, '_git', record)
    assert [f['path'] for f in c.rewind_preview(0)['files']] == [path.name]
    assert f':(literal){path.name}' in copied and '.' not in copied
    assert f':(literal){other.name}' not in copied
    path.write_text('later edit')
    status, data = project.request(f'/api/sessions/{c.dir.name}/rewind', {'n': 0, 'what': 'both'})
    assert status == 409 and 'changed after the agent edited it' in data['error']
    assert path.read_text() == 'later edit' and f':(literal){other.name}' not in copied
    assert {p for _, p in c.snaps.changes_since(commit)} == {path.name, other.name}


def test_late_checkpoint_does_not_reinstate_a_withdrawn_message(project, monkeypatch):
    from fakes import FakeResponses, say

    server = FakeResponses([[say('First answer')], [say('Second answer')], [say('New answer')]])
    session.save_setting('api_base', server.url)
    c = conversation(project)
    release = threading.Event()
    checkpoint = c.snaps.checkpoint
    monkeypatch.setattr(c.snaps, 'checkpoint', lambda label: release.wait(15) and checkpoint(label))
    try:
        for text in ['First question', 'Withdrawn question']:
            c.send(text)
            c.worker.join(5)
            assert not c.busy and not c._last_snap.is_set()
        status, data = project.request(f'/api/sessions/{c.dir.name}/rewind', {'n': 1, 'what': 'conversation'})
        assert status == 200 and data['text'] == 'Withdrawn question' and not c._last_snap.is_set()
        release.set()
        assert c._last_snap.wait(10)
        assert [r['text'] for r in c.messages()] == ['First question']
        assert c.messages()[0]['commit'] == c.snaps.entries()[0]['commit']
        c.send('New question')
        c.worker.join(5)
        sent = str(server.requests[-1]['input'])
        assert 'First question' in sent and 'New question' in sent
        assert 'Withdrawn question' not in sent and 'rewound the conversation' not in sent
    finally:
        release.set()
        c.worker.join(5)
        c._wait_snapshot()
        server.close()


def test_an_empty_file_only_rewind_keeps_the_checkpoint(project):
    c = conversation(project)
    commit = message(c, 'No changes')
    c.snaps.finish(commit, commit)
    status, data = project.request(f'/api/sessions/{c.dir.name}/rewind', {'n': 0, 'what': 'code'})
    assert status == 409 and 'not changed' in data['error']
    assert c.snaps.has_checkpoint(commit)


def test_undo_requires_the_checkpoint_shown_before_another_turn(project):
    c = conversation(project)
    at = f'/api/sessions/{c.dir.name}'
    one, two = c.cwd / 'parent1', c.cwd / 'parent2'
    first = message(c, 'first')
    one.write_bytes(b'A')
    finish(c, first)
    review = project.request(at + '/changes')[1]
    assert review['commit'] == first and [f['path'] for f in review['files']] == ['parent1']
    second = message(c, 'second')
    two.write_bytes(b'B')
    finish(c, second)
    entries = c.snaps.entries()
    for body in [{'commit': review['commit']}, {}, {'commit': None}]:
        status, data = project.request(at + '/undo', {'expected_cwd': str(c.cwd), **body})
        assert status == 409 and 'checkpoint changed' in data['error']
        assert one.read_bytes() == b'A' and two.read_bytes() == b'B' and c.snaps.entries() == entries
    fresh = project.request(at + '/changes')[1]
    status, data = project.request(at + '/undo', {'expected_cwd': str(c.cwd), 'commit': fresh['commit']})
    assert status == 200 and data['files'] == [{'status': 'A', 'path': 'parent2'}]
    assert one.read_bytes() == b'A' and not two.exists()


@pytest.mark.parametrize('retry', [False, True])
def test_branch_inherits_only_the_kept_turns_and_their_retries(project, retry):
    c = conversation(project)
    a, b = c.cwd / 'a.txt', c.cwd / 'b.txt'
    first = message(c, 'first')
    a.write_bytes(b'A')
    finish(c, first)
    if retry:
        again = c.snaps.checkpoint('Try again')
        a.write_bytes(b'A2')
        finish(c, again)
    first_items = list(c.agent.items)
    kept = c.snaps.entries()
    second = message(c, 'second')
    b.write_bytes(b'B')
    finish(c, second)
    original = c.snaps.index.read_bytes()
    child = project.hub.controller(c.branch(0).name)
    assert [e['text'] for e in child.asked()] == [e['text'] for e in child.messages()] == ['first']
    assert child.agent.items == first_items and child.snaps.entries() == kept
    assert [f['path'] for f in preview(project, child)['files']] == ['a.txt']
    at = f'/api/sessions/{child.dir.name}'
    status, data = project.request(at + '/undo', {'commit': kept[-1]['commit']})
    assert status == 200 and data['label'] == kept[-1]['label']
    assert (a.read_bytes() == b'A' if retry else not a.exists()) and b.read_bytes() == b'B'
    assert c.snaps.index.read_bytes() == original and [e['text'] for e in c.asked()] == ['first', 'second']
    assert len(c.agent.items) == 2 and [f['path'] for f in preview(project, c, 1)['files']] == ['b.txt']
