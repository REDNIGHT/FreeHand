"""A conversation continues on a model of another saved connection, in the terminal and in the browser."""
from __future__ import annotations

import json

import pytest

from fake_providers import FakeChat
from fakes import FakeResponses, call, say
from freehand import connections, control, session
from repl_driver import Driver, wait_until


@pytest.fixture
def services(monkeypatch):
    """The default connection is a Responses service; "Work" is a Chat Completions one with its own key."""
    source = FakeResponses([[say("from the source")], [say("source again")]])
    work = FakeChat([{"content": "from work"}])
    monkeypatch.setenv("SOURCE_KEY", "fake-source-key")
    session.write_settings({"provider": "openai-responses", "api_base": source.url, "auth": "api_key",
                            "api_key_env": "SOURCE_KEY", "model": "source-model"})
    cid = connections.mutate({"name": "Work", "key": "fake-work-key", "config": {
        "provider": "openai-chat", "api_base": work.url + "/v1", "auth": "api_key"}})["id"]
    connections.mutate({"operation": "models", "id": "current", "models": ["source-model"]})
    connections.mutate({"operation": "models", "id": cid, "models": ["work-model"]})
    try:
        yield source, work, cid
    finally:
        source.close()
        work.close()


def sent_text(request):
    return json.dumps(request.get("messages") or request.get("input"))


def bearer(headers):
    return next(v for k, v in headers.items() if k.lower() == "authorization")


def run(c, text):
    c.send(text)
    wait_until(lambda: not c.busy, what="the turn to end")


def test_terminal_model_picker_moves_a_conversation(tmp_path, services):
    source, work, cid = services
    drv = Driver(session.create(tmp_path, interactive=True), tmp_path)
    try:
        drv.turn("first question")
        d, settings = drv.app.dir, session.settings_path().read_bytes()
        drv.send("/model\r")
        wait_until(lambda: drv.app.asking == "Model", what="model picker")
        drv.send("work-model\r")
        wait_until(lambda: drv.app.asking is None and drv.app.prompt.app.is_running, what="model choice")
        cfg = drv.app.agent.cfg
        assert drv.app.dir == d and (cfg["connection_id"], cfg["model"], cfg["provider"]) == (
            cid, "work-model", "openai-chat")
        assert "Model: work-model · Work" in drv.out and "transcript was converted" in drv.out
        assert json.loads((d / "config.json").read_text())["api_base"] == work.url + "/v1"
        assert session.settings_path().read_bytes() == settings      # new sessions keep their default
        drv.turn("second question")
        assert "from work" in drv.out and work.paths == ["/v1/chat/completions"]
        assert work.requests[0]["model"] == "work-model" and len(source.requests) == 1
        assert bearer(work.headers[0]) == "Bearer fake-work-key"
        assert all(part in sent_text(work.requests[0]) for part in ("first question", "from the source"))
        journal = (drv.app.agent.log_dir / "journal.jsonl").read_text(encoding="utf-8").splitlines()
        assert [e["after"] for e in map(json.loads, journal) if e["kind"] == "connection_switch"] == [cid]
    finally:
        drv.quit()


def test_browser_moves_a_conversation_and_back(tmp_path, services, monkeypatch):
    source, work, cid = services
    windows = {"source-model": 100000, "work-model": 200000}
    monkeypatch.setattr(session, "context_window", lambda model, **kwargs: windows.get(model))
    c = control.Controller(session.create(tmp_path, interactive=True), tmp_path)
    try:
        run(c, "first question")
        settings = session.settings_path().read_bytes()
        c.configure("model", "work-model", cid)
        state = c.state()
        assert state["compaction_status"]["limit"] == 80000
        assert (state["connection"], state["model"], state["provider"]) == (cid, "work-model", "openai-chat")
        run(c, "second question")
        assert work.requests[0]["model"] == "work-model" and "first question" in sent_text(work.requests[0])
        c.configure("model", "source-model", "current")
        run(c, "third question")
        assert len(source.requests) == 2 and source.requests[1]["model"] == "source-model"
        assert all(part in sent_text(source.requests[1]) for part in ("first question", "from work"))
        assert bearer(source.headers[1]) == "Bearer fake-source-key"
        assert session.settings_path().read_bytes() == settings
        reopened = control.Controller(c.dir, tmp_path)
        assert reopened.state()["compaction_status"]["limit"] == 80000
        assert reopened.state()["connection"] == "current" and reopened.agent.provider.name == "openai-responses"
        reopened.closed = True
    finally:
        c.closed = True


def test_connection_round_trip_preserves_one_tool_pair_without_running_it_again(tmp_path, services):
    source, work, cid = services
    source.script.insert(0, [call("bash", 1, command="echo ran >> runs", description="record once", timeout_s=5)])
    c = control.Controller(session.create(tmp_path, interactive=True), tmp_path, user_input=True)
    try:
        run(c, "first")
        c.configure("model", "work-model", cid)
        run(c, "second")
        chat = work.requests[-1]["messages"]
        calls = [call["id"] for m in chat for call in m.get("tool_calls", [])]
        assert len(calls) == 1 and calls == [m["tool_call_id"] for m in chat if m["role"] == "tool"]
        c.configure("model", "source-model", "current")
        run(c, "third")
        items = source.requests[-1]["input"]
        assert [i["call_id"] for i in items if i.get("type") == "function_call"] == calls
        assert [i["call_id"] for i in items if i.get("type") == "function_call_output"] == calls
        assert (tmp_path / "runs").read_text().splitlines() == ["ran"]
    finally:
        c.closed = True


def test_a_model_of_another_connection_chosen_mid_turn_waits_for_the_turn_to_end(tmp_path, services):
    _, _, cid = services
    c = control.Controller(session.create(tmp_path, interactive=True), tmp_path)
    try:
        c.busy = True
        c.configure("model", "work-model", cid)
        assert c.state()["pending"] == {"model": "work-model", "connection": cid}
        c.configure("model", "another-source-model")          # the last choice wins, and it names no connection
        assert c.pending == {"model": "another-source-model"}
        c.configure("model", "work-model", cid)
        assert c.agent.cfg["connection_id"] == "current"
        c.busy = False
        assert c.apply_pending() is None and not c.pending
        assert (c.agent.cfg["connection_id"], c.agent.cfg["model"]) == (cid, "work-model")
    finally:
        c.closed = True


def test_a_queued_message_uses_the_connection_selected_during_the_first_turn(tmp_path, services, monkeypatch):
    source, work, cid = services
    c = control.Controller(session.create(tmp_path, interactive=True), tmp_path)
    original = c.agent.call_model

    def call_model():
        if not source.requests:
            c.configure("model", "work-model", cid)
            c.send("queued question", mode="queue")
        return original()

    try:
        monkeypatch.setattr(c.agent, "call_model", call_model)
        run(c, "first question")
        assert len(source.requests) == len(work.requests) == 1
        assert work.requests[0]["model"] == "work-model"
        assert "queued question" in sent_text(work.requests[0])
        assert c.state()["connection"] == cid and not c.pending
    finally:
        c.closed = True


def test_removing_a_pending_connection_returns_the_queue_without_sending_to_either_service(tmp_path, services):
    source, work, cid = services
    c = control.Controller(session.create(tmp_path, interactive=True), tmp_path)

    def first(_body):
        c.configure("model", "work-model", cid)
        c.send("only for work", mode="queue")
        connections.mutate({"operation": "delete", "id": cid, "confirm": True})
        return [say("first done")]

    source.script[0] = first
    try:
        run(c, "first question")
        assert len(source.requests) == 1 and "only for work" not in sent_text(source.requests[0])
        assert not work.requests and c.state()["connection"] == "current"
        assert [e["texts"] for e in c.buffer if e["type"] == "returned"] == [["only for work"]]
        assert [e["problem"] for e in c.buffer if e["type"] == "idle"] == ["Connection not found."]
    finally:
        c.closed = True


def test_a_connection_that_cannot_be_used_leaves_the_conversation_where_it_is(tmp_path, services):
    locked = connections.mutate({"name": "Locked", "config": {
        "provider": "anthropic", "auth": "api_key", "api_key_env": "MISSING_KEY"}})["id"]
    c = control.Controller(session.create(tmp_path, interactive=True), tmp_path)
    try:
        before = dict(c.agent.cfg)
        with pytest.raises(control.ControlError, match="Sign in to Locked"):
            c.configure("model", "claude-model", locked)
        with pytest.raises(control.ControlError, match="Connection not found"):
            c.configure("model", "work-model", "no-such-connection")
        assert c.agent.cfg == before and json.loads((c.dir / "config.json").read_text())["model"] == "source-model"
    finally:
        c.closed = True


def test_the_same_api_format_keeps_the_transcript_as_it_is(tmp_path, services):
    source, _, _ = services
    other = FakeResponses([[say("from the other")]])
    c = None
    try:
        cid = connections.mutate({"name": "Other", "key": "fake-other-key", "config": {
            "provider": "openai-responses", "api_base": other.url, "auth": "api_key",
            "api_key_env": "OTHER_KEY", "max_output_tokens": 800}})["id"]
        c = control.Controller(session.create(tmp_path, interactive=True), tmp_path)
        run(c, "first question")
        items = json.loads(json.dumps(c.agent.items))
        c.configure("model", "other-model", cid)
        assert c.agent.items == items and c.agent.cfg["max_output_tokens"] == 800
        run(c, "second question")
        assert other.requests[0]["model"] == "other-model" and other.requests[0]["max_output_tokens"] == 800
        assert bearer(other.headers[0]) == "Bearer fake-other-key" and len(source.requests) == 1
        c.configure("model", "source-model", "current")
        assert c.agent.cfg.get("max_output_tokens") is None      # what the other connection set does not stay
    finally:
        if c:
            c.closed = True
        other.close()


def test_an_effort_the_other_connection_does_not_take_is_not_carried_over(tmp_path, services):
    home, work, cid = services
    changes, _ = connections.session_route(cid, "work-model", tmp_path, "persistent")
    assert changes["reasoning_effort"] in session.model_efforts(changes, "work-model")
    assert changes["reasoning_effort"] != "persistent"
    kept, _ = connections.session_route(cid, "work-model", tmp_path, "low")
    assert kept["reasoning_effort"] == "low"


def test_terminal_model_picker_has_a_list_for_each_connection(tmp_path, services, monkeypatch):
    source, work, cid = services
    connections.mutate({"operation": "models", "id": cid, "models": ["work-model", "work-large"]})
    drv = Driver(session.create(tmp_path, interactive=True), tmp_path)
    asked = {}
    select = drv.app.select

    def recorded(title, rows, **more):
        asked.update(more, rows=rows)
        return select(title, rows, **more)

    monkeypatch.setattr(drv.app, "select", recorded)
    try:
        drv.turn("first question")
        drv.send("/model\r")
        wait_until(lambda: drv.app.asking == "Model", what="model picker")
        assert asked["tabs"][1:] == ["Work"] and asked["tab_of"] == [0, 1, 1]
        assert [label for label, _ in asked["rows"]] == ["source-model", "work-model", "work-large"]
        assert "Continues this conversation on Work" in asked["subtitle"][1]
        drv.send("\x1b[C\x1b[B\r")                     # → the Work list, ↓ its second model: no long way down
        wait_until(lambda: drv.app.asking is None and drv.app.prompt.app.is_running, what="model choice")
        cfg = drv.app.agent.cfg
        assert (cfg["connection_id"], cfg["model"]) == (cid, "work-large")
        drv.send("/model\r")
        wait_until(lambda: drv.app.asking == "Model", what="model picker")
        assert asked["tabs"][0] == "Work" and asked["tab_of"] == [0, 0, 1]     # the list in view is its own now
        drv.send("\x1b[Ctyped-name\r")                 # a name typed in another connection's list is used there
        wait_until(lambda: drv.app.asking is None and drv.app.prompt.app.is_running, what="model choice")
        cfg = drv.app.agent.cfg
        assert (cfg.get("connection_id") or "current", cfg["model"], cfg["provider"]) == (
            "current", "typed-name", "openai-responses")
    finally:
        drv.quit()


def test_session_window_scoped_to_connection_and_model(tmp_path, services, monkeypatch):
    _, _, cid = services
    monkeypatch.setattr(session, 'context_window', lambda model: None)
    folder = session.create(tmp_path, interactive=True)
    c = control.Controller(folder, tmp_path)
    try:
        defaults = session.settings_path().read_bytes()
        for invalid in (True, -1, 0, 1.5, '500000', 100_000_001):
            with pytest.raises(control.ControlError):
                c.configure('session_window', invalid)
        c.configure('session_window', 500000)
        assert c.state()['compaction_status']['limit'] == 500000 - 16384
        c.configure('model', 'source-model', cid)
        assert c.state()['context_window'] is None
        c.configure('session_window', 300000)
        c.configure('model', 'source-model', 'current')
        assert c.state()['context_window'] == 500000
        assert session.settings_path().read_bytes() == defaults
        c.busy = True
        c.configure('session_window', 200000)
        c.configure('model', 'second-model', session_only=True)
        assert c.state()['context_window'] == 500000
        c.busy = False
        assert c.apply_pending() is None
        assert c.state()['context_window'] is None
        c.closed = True
        c = control.Controller(folder, tmp_path)
        c.configure('model', 'source-model', session_only=True)
        assert c.state()['context_window'] == 200000
        monkeypatch.setattr(session, 'context_window', lambda model: 800000)
        c.configure('session_window', None)
        assert c.state()['context_window'] == 800000 and c.state()['compaction_status']['limit'] == 800000 - 16384
    finally:
        c.closed = True


@pytest.mark.parametrize('cross_format', [True, False])
def test_failed_route_save_keeps_the_next_request_on_the_original_service(
        tmp_path, services, monkeypatch, cross_format):
    source, work, cid = services
    other = FakeResponses([[say('must not receive')]])
    c = control.Controller(session.create(tmp_path, interactive=True), tmp_path)
    try:
        if not cross_format:
            cfg = dict(provider='openai-responses', model='work-model', api_base=other.url, auth='none')
            cid = connections.mutate({'name': 'Secondary', 'config': cfg})['id']
        run(c, 'first')
        c._wait_snapshot()
        config, transcript = c.dir / 'config.json', c.dir / 'transcript.json'
        before = config.read_bytes(), transcript.read_bytes()
        write = session._atomic_write_json

        def fail(path, data):
            if path == config:
                raise PermissionError('test configuration not writable')
            write(path, data)

        with monkeypatch.context() as patch:
            patch.setattr(session, '_atomic_write_json', fail)
            with pytest.raises(control.ControlError, match='not writable'):
                c.configure('model', 'work-model', cid)
        assert (config.read_bytes(), transcript.read_bytes()) == before
        assert c.state()['connection'] == 'current'
        run(c, 'second')
        assert len(source.requests) == 2 and not work.requests and not other.requests
        assert 'first' in sent_text(source.requests[-1])
    finally:
        c.closed = True
        other.close()
