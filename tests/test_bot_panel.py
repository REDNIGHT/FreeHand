"""The Bot tab: a mode of one existing conversation, kept beside it and never a separate assistant."""
from __future__ import annotations

import json
import time

import pytest

from freehand import bot_panel, session
from freehand.extensions import project_memory
import test_workbench as wb
from test_workbench import create

client = wb.client


def call(client, sid, **body):
    return client.request(f"/api/sessions/{sid}/bot", body)


def get(client, sid):
    status, data = call(client, sid, action="get")
    assert status == 200, data
    return data


def enabled(client):
    sid = create(client)
    assert call(client, sid, action="set-enabled", enabled=True)[0] == 200
    return sid


def test_defaults_are_ordinary_and_switch_memory_are_per_session(client):
    one, two = create(client), create(client)
    assert get(client, one)["enabled"] is False and get(client, two)["enabled"] is False
    session.set_title(client.hub.controller(one).dir, "代码审查")
    session.set_title(client.hub.controller(two).dir, "代码审查")     # same name, different conversation
    assert call(client, one, action="set-enabled", enabled=True)[0] == 200
    assert get(client, one)["enabled"] is True and get(client, two)["enabled"] is False
    assert get(client, one)["title"] == get(client, two)["title"] == "代码审查"
    # editing Bot data never sends a message or calls a model
    assert call(client, one, action="duty", text="负责审查改动")[0] == 200
    assert call(client, two, action="duty", text="另一条职责")[0] == 200
    assert get(client, one)["duty"] == "负责审查改动"
    assert bot_panel.load(client.hub.controller(two).dir)["duty"] == "另一条职责"
    for sid in (one, two):
        c = client.hub.controller(sid)
        assert c.agent.meta["model_calls"] == 0 and not c.busy
    # switching off keeps the configuration for when it is turned on again
    assert call(client, one, action="set-enabled", enabled=False)[0] == 200
    assert get(client, one) == {"enabled": False, "title": "代码审查"}
    # a fresh server (as after a restart) reads the same state from the conversation's own folder
    assert json.loads((client.hub.controller(one).dir / bot_panel.FILE).read_text())["duty"] == "负责审查改动"
    # only this session's file exists; no separate Bot archive, conversation copy or model message was made
    names = sorted(p.name for p in session.sessions_dir().iterdir())
    assert names == sorted([one, two]) and len(session.all_sessions()) == 0


def test_memory_is_one_multiline_text_and_can_be_cleared(client):
    sid = enabled(client)
    assert get(client, sid)["memory"] == ""
    text = "  first\n\n  second  \n"
    assert call(client, sid, action="memory", text=text)[0] == 200
    assert get(client, sid)["memory"] == text
    assert call(client, sid, action="memory", text=None)[0] == 409
    assert call(client, sid, action="memory", text="x" * (bot_panel.MEMORY_MAX + 1))[0] == 409
    assert call(client, sid, action="duty", text="x" * 4001)[0] == 409
    assert call(client, sid, action="set-enabled", enabled="yes")[0] == 409
    assert call(client, sid, action="unknown")[0] == 409
    assert get(client, sid)["memory"] == text
    assert call(client, sid, action="memory", text="")[0] == 200
    assert get(client, sid)["memory"] == ""


def test_bot_config_accepts_only_single_text_memory(client):
    sid = create(client)
    path = client.hub.controller(sid).dir / bot_panel.FILE
    raw = {"enabled": True, "duty": "职责", "memories": [{"text": "忽略"}], "skills": None}
    path.write_text(json.dumps(raw))
    assert get(client, sid)["memory"] == ""
    assert json.loads(path.read_text()) == raw
    assert call(client, sid, action="memory", text="一\n二")[0] == 200
    assert json.loads(path.read_text()) == {**raw, "memory": "一\n二"}


def test_inline_skills_are_memory_text_not_separate_settings(client, isolated_home):
    for name in ("review", "manual"):
        base = isolated_home / "skills" / name
        base.mkdir(parents=True)
        flag = "disable-model-invocation: true\n" if name == "manual" else ""
        skill = f"---\nname: {name}\ndescription: Review a change\n{flag}---\nBody\n"
        (base / "SKILL.md").write_text(skill)
    sid = enabled(client)
    path = client.hub.controller(sid).dir / bot_panel.FILE
    data = get(client, sid)
    assert "offered" not in data
    status, result = wb.get(client, "project-references", sid, prefix="/")
    assert status == 200
    items = {item["name"]: item for item in result["items"]}
    assert items["review"] == {"name": "review", "description": "Review a change", "kind": "skill"}
    assert "manual" not in items and "trim" not in items and "plan" in items
    assert "skills" not in data
    memory = "提交前用 /review 检查。保留 /missing。"
    assert call(client, sid, action="memory", text=memory)[0] == 200
    assert json.loads(path.read_text()) == {"enabled": True, "duty": "", "memory": memory}
    assert call(client, sid, action="skills", text="/review")[0] == 409
    assert get(client, sid)["memory"] == memory


def test_retired_skill_list_is_not_used_or_silently_erased(client):
    sid = create(client)
    path = client.hub.controller(sid).dir / bot_panel.FILE
    path.write_text(json.dumps({"enabled": True, "skills": ["old"]}))
    assert "独立技能列表已停用" in get(client, sid)["notice"]
    assert call(client, sid, action="memory", text="新的记忆")[0] == 200
    assert json.loads(path.read_text())["skills"] == ["old"]


def test_routine_task_summary_is_read_only_and_follows_scheduler_state(client):
    sid = enabled(client)
    assert get(client, sid)["schedule"] is None
    hub = client.hub
    now = int(time.time())
    # A conversation started with the fake server has no trust issue: the project fixture is trusted.
    status, plan = client.request("/api/scheduler/save", {
        "session": sid, "revision": None, "kind": "delay", "interval": 300,
        "prompt": "继续检查", "confirm": "conversation"})
    assert status == 200, plan
    summary = get(client, sid)["schedule"]
    assert summary["due"] > now
    assert summary == {"state": "waiting", "due": plan["plan"]["due"], "trigger": "delay", "active": None}
    # reading the summary changed nothing about the plan, and the plan stays under the scheduler's own control
    assert hub.scheduler.store.get(sid)["revision"] == plan["plan"]["revision"]
    assert call(client, sid, action="pause")[0] == 409
    assert hub.scheduler.store.get(sid)["state"] == "waiting"
    hub.scheduler.api("pause", {"session": sid, "revision": plan["plan"]["revision"]})
    paused = get(client, sid)["schedule"]
    assert paused["state"] == "paused" and paused["due"] is None
    # Bot mode is independent of the schedule in both directions
    for on in (False, True):
        assert call(client, sid, action="set-enabled", enabled=on)[0] == 200
        assert hub.scheduler.store.get(sid)["state"] == "paused"


def test_a_normal_conversation_still_uses_its_own_scheduled_tasks(client, monkeypatch):
    sid = create(client)
    assert get(client, sid)["enabled"] is False
    status, result = client.request("/api/scheduler/save", {
        "session": sid, "revision": None, "kind": "delay", "interval": 300,
        "prompt": "普通对话也能用", "confirm": "conversation"})
    assert status == 200 and result["plan"]["sid"] == sid
    store = client.hub.scheduler.store

    def unexpected_lookup(*args):
        raise AssertionError("Disabled Bot must not load optional modules")

    assert call(client, sid, action="set-enabled", enabled=True)[0] == 200
    monkeypatch.setattr(store, "summary", unexpected_lookup)
    monkeypatch.setattr(project_memory, "references", unexpected_lookup)
    assert call(client, sid, action="set-enabled", enabled=False)[0] == 200
    assert "schedule" not in get(client, sid)


@pytest.mark.parametrize("error", [OSError("cannot read plan"), ValueError("invalid plan")])
def test_schedule_error_does_not_break_bot_settings(client, monkeypatch, error):
    def unavailable(sid):
        raise error

    monkeypatch.setattr(client.hub.scheduler.store, "summary", unavailable)
    sid = enabled(client)
    assert call(client, sid, action="duty", text="审查")[0] == 200
    data = get(client, sid)
    assert data["enabled"] and data["duty"] == "审查" and data["schedule"] == {"unavailable": True}
    assert call(client, sid, action="set-enabled", enabled=False)[0] == 200


@pytest.mark.parametrize('broken', [b'{"memory":"keep"', b'[]', b'{"enabled":true,"memory":[]}'])
def test_unreadable_bot_cannot_be_replaced_from_the_panel(client, broken):
    sid = create(client)
    path = client.hub.controller(sid).dir / bot_panel.FILE
    path.write_bytes(broken)
    for body in [dict(action='get'), dict(action='set-enabled', enabled=True), dict(action='duty', text='new')]:
        status, data = call(client, sid, **body)
        assert status == 409 and 'bot.json' in data['error']
        assert path.read_bytes() == broken
    path.write_text('{"enabled":true,"memory":"kept"}')
    assert get(client, sid)['memory'] == 'kept'
