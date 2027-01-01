"""Interactive checkpoint indexes must never be silently reset or point at the wrong turn."""
import io
from pathlib import Path

import pytest
from rich.console import Console

from freehand import control, session, ui
from freehand.runtime import osutil
from test_rewind_preview import conversation, finish, message, project as project_fixture
from test_workspace_context import model as model_fixture

project = project_fixture
model = model_fixture


def two_turns(project):
    c = conversation(project)
    for label in ['first', 'second']:
        start = message(c, label)
        (c.cwd / label).write_bytes(label.encode())
        finish(c, start)
    c.agent.save_meta()
    return c


@pytest.mark.parametrize('name', ['messages.json', 'snapshots.json'])
@pytest.mark.parametrize('damage', [b'[', b'{}', b'[null]', None])
def test_corrupt_index_blocks_interactive_send_and_preserves_both_indexes(project, model, monkeypatch, name, damage):
    c = two_turns(project)
    path = c.dir / name
    valid = path.read_bytes()
    read = osutil.read_text

    def unreadable(file):
        if file == path:
            raise PermissionError('cannot read')
        return read(file)

    if damage is not None:
        path.write_bytes(damage)
    before = {p: p.read_bytes() for p in [c.dir / 'messages.json', c.snaps.index]}
    with monkeypatch.context() as patch:
        if damage is None:
            patch.setattr(osutil, 'read_text', unreadable)
        status, data = project.request(f'/api/sessions/{c.dir.name}/message', {'text': 'next'})
        if c.worker:
            c.worker.join(5)
            c._wait_snapshot()
        assert status == 409 and name in data['error'] and not c.busy and not model.requests
        assert all(p.read_bytes() == original for p, original in before.items())
        assert [e['text'] for e in c.asked()] == ['first', 'second']
    path.write_bytes(valid)
    assert [f['path'] for f in c.rewind_preview(1)['files']] == ['second']


@pytest.mark.parametrize('step', ['save_transcript', 'journal', 'save_meta', 'messages.json'])
def test_incomplete_rewind_blocks_wrong_file_target_after_reopen(project, monkeypatch, step):
    c = two_turns(project)
    index = c.dir / 'messages.json'
    before = index.read_bytes()
    replace = osutil.replace

    def full(*args, **kwargs):
        raise OSError('no space left')

    def fail_replace(source, target):
        if Path(target) == index:
            full()
        replace(source, target)

    at = f'/api/sessions/{c.dir.name}'
    with monkeypatch.context() as patch:
        if step == 'messages.json':
            patch.setattr(osutil, 'replace', fail_replace)
        else:
            patch.setattr(c.agent, step, full)
        status, data = project.request(at + '/rewind', {'n': 1, 'what': 'conversation'})
    assert status == 409 and 'Rewind' in data['error']
    assert index.read_bytes() == before
    reopened = control.Controller(c.dir, c.cwd)
    try:
        assert len(reopened.asked()) == (2 if step in ('save_transcript', 'journal') else 1)
        assert len(reopened.agent.items) == (2 if step == 'save_transcript' else 1)
        assert project.request(at + '/rewind-preview?n=0')[0] == 409
        assert project.request(at + '/rewind', {'n': 0, 'what': 'code'})[0] == 409
        with pytest.raises((control.ControlError, session.SettingsError), match='Rewind'):
            reopened.rewind_preview(0)
        for name in ['first', 'second']:
            assert (c.cwd / name).read_bytes() == name.encode()
    finally:
        reopened.closed = True


@pytest.mark.parametrize('name', ['messages.json', 'snapshots.json'])
def test_terminal_refuses_to_append_to_a_broken_index(project, model, name):
    c = two_turns(project)
    out = io.StringIO()
    app = ui.Interactive(c.dir, c.cwd, console=Console(file=out, width=160, force_terminal=False))
    index = c.dir / name
    index.write_bytes(b'{')
    assert not app.send('next')
    assert name in out.getvalue() and index.read_bytes() == b'{' and app.agent.meta['model_calls'] == 0


def test_surplus_message_record_is_not_aligned_to_an_earlier_turn(project):
    c = two_turns(project)
    c.agent.journal('rewind', users=1)
    c.mine()
    at = f'/api/sessions/{c.dir.name}'
    status, data = project.request(at + '/rewind-preview?n=0')
    assert status == 409 and 'messages.json' in data['error']
    assert project.request(at + '/rewind', {'n': 0, 'what': 'code'})[0] == 409
    assert project.request(at + '/branch', {'n': 0})[0] == 409
    assert (c.cwd / 'second').read_bytes() == b'second'


def test_unreadable_index_blocks_direct_and_queued_turns_even_when_interface_preflight_succeeded(project, model):
    import threading
    from fakes import say
    from repl_driver import wait_until

    c = conversation(project)
    gate = threading.Event()
    model.script[0] = lambda _: gate.wait(20) and [say('done')]
    try:
        c.send('first')
        wait_until(lambda: bool(model.requests))
        c._wait_snapshot()
        assert c.send('later', mode='queue') == 'queued'
        path = c.dir / 'messages.json'
        path.write_bytes(b'[')
    finally:
        gate.set()
    c.worker.join(15)
    assert not c.busy and len(model.requests) == 1
    assert any(e['texts'] == ['later'] for e in c.pending_returns.values())
    with pytest.raises(session.SettingsError, match='messages.json'):
        c.send('do not start', unattended=True)
    assert path.read_bytes() == b'[' and not c.busy
