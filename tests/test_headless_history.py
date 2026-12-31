"""Headless turns keep the history and file checkpoints a later session needs."""
from __future__ import annotations

import io
import json

import pytest
from rich.console import Console

from fakes import FakeResponses, make_session, say, transcript
from freehand import export, ui


def journal(h):
    return [json.loads(line) for line in (h / "log" / "journal.jsonl").read_text().splitlines()]


def records(h):
    return json.loads((h / "messages.json").read_text())


def test_the_first_headless_turn_is_journaled_and_recorded(tmp_path):
    srv = FakeResponses([[say("first answer")]])
    try:
        h = make_session(tmp_path, srv.url)
        (h / "task.md").write_text("hello there", encoding="utf-8")
        rc, _ = ui.run_headless(h, console=Console(file=io.StringIO()))
        assert rc == 0
        assert [e["text"] for e in journal(h) if e["kind"] == "user"] == ["hello there"]
        assert [e["text"] for e in export.timeline(h) if e["kind"] == "user"] == ["hello there"]
        saved = records(h)
        assert saved[0]["text"] == "hello there"
        assert saved[0]["commit"]
        assert (h / "snapshots.json").is_file()
    finally:
        srv.close()


@pytest.mark.parametrize("message", [None, "not this one"])
def test_a_headless_turn_refused_as_busy_leaves_no_message_record(tmp_path, message):
    from freehand.runtime.agent import Agent
    h = make_session(tmp_path, "http://127.0.0.1:1")
    holder = Agent(h)
    with holder._session_lock():
        output = io.StringIO()
        assert ui.run_headless(h, console=Console(file=output), message=message) == (2, "")
        assert "already running" in output.getvalue()
    assert not (h / "snapshots.json").exists()
    assert not (h / "messages.json").exists()


def test_a_resumed_headless_turn_gets_its_own_record(tmp_path):
    srv = FakeResponses([[say("first answer")], [say("second answer")]])
    try:
        h = make_session(tmp_path, srv.url)
        (h / "task.md").write_text("first question", encoding="utf-8")
        assert ui.run_headless(h, console=Console(file=io.StringIO()))[0] == 0
        before = len(json.loads((h / "transcript.json").read_text())["items"])
        assert ui.run_headless(h, console=Console(file=io.StringIO()), message="second question")[0] == 0
        saved = records(h)
        assert [row["text"] for row in saved] == ["first question", "second question"]
        assert saved[1]["commit"] and saved[1]["items"] == before
        assert [e["text"] for e in export.timeline(h) if e["kind"] == "user"] == [
            "first question", "second question"]
    finally:
        srv.close()


@pytest.mark.parametrize('damaged', ['[', '{}'])
@pytest.mark.parametrize('follow_up', [False, True])
def test_headless_restarts_a_malformed_rewind_index_without_losing_the_conversation(tmp_path, damaged, follow_up):
    expected = ['first', 'next'] if follow_up else ['first']
    srv = FakeResponses([[say('first answer')], [say('second answer')]])
    try:
        h = make_session(tmp_path, srv.url)
        (h / 'task.md').write_text('first', encoding='utf-8')
        console = Console(file=io.StringIO())
        if follow_up:
            assert ui.run_headless(h, console=console)[0] == 0
        before = transcript(h) if follow_up else []
        (h / 'messages.json').write_text(damaged, encoding='utf-8')
        response = io.StringIO()
        rc, _ = ui.run_headless(h, console=console, json_out=response, message='next' if follow_up else None)
        assert rc == 0 and len(srv.requests) == len(expected)
        result = json.loads(response.getvalue().splitlines()[-1])
        assert result['status'] == ('replied' if follow_up else 'done')
        record, = records(h)
        assert record['text'] == expected[-1]
        assert record['commit'] and record['items'] == len(before)
        assert transcript(h)[:len(before)] == before
        assert [e['text'] for e in journal(h) if e['kind'] == 'user'] == expected
    finally:
        srv.close()
