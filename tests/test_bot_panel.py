"""The Bot tab: a mode of one existing conversation, kept beside it and never a separate assistant."""
from __future__ import annotations

import json
import time

from freehand import bot_panel, session
import test_workbench as wb
from test_workbench import create

client = wb.client


def call(client, sid, **body):
    return client.request(f"/api/sessions/{sid}/bot", body)


def get(client, sid):
    status, data = call(client, sid, action="get")
    assert status == 200, data
    return data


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
    assert get(client, one)["duty"] == "负责审查改动" and get(client, two)["duty"] == "另一条职责"
    for sid in (one, two):
        c = client.hub.controller(sid)
        assert c.agent.meta["model_calls"] == 0 and not c.busy
    # switching off keeps the configuration for when it is turned on again
    assert call(client, one, action="set-enabled", enabled=False)[0] == 200
    again = get(client, one)
    assert again["enabled"] is False and again["duty"] == "负责审查改动"
    # a fresh server (as after a restart) reads the same state from the conversation's own folder
    assert json.loads((client.hub.controller(one).dir / bot_panel.FILE).read_text())["duty"] == "负责审查改动"
    # only this session's file exists; no separate Bot archive, conversation copy or model message was made
    names = sorted(p.name for p in session.sessions_dir().iterdir())
    assert names == sorted([one, two]) and len(session.all_sessions()) == 0


def test_memory_is_one_multiline_text_and_can_be_cleared(client):
    sid = create(client)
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


def test_old_memories_join_in_order_without_truncation_or_resurrection(client):
    sid = create(client)
    path = client.hub.controller(sid).dir / bot_panel.FILE
    first = "一" * 4000
    old = {"enabled": True, "duty": "职责", "memories": [{"id": "a", "text": first}, {"id": "b", "text": "二\n三"}]}
    path.write_text(json.dumps(old))
    merged = first + "\n二\n三"
    assert get(client, sid)["memory"] == merged
    assert json.loads(path.read_text()) == old
    assert call(client, sid, action="memory", text=merged + "\n四")[0] == 200
    saved = json.loads(path.read_text())
    assert saved == {"enabled": True, "duty": "职责", "memory": merged + "\n四", "skills": []}
    assert call(client, sid, action="memory", text="")[0] == 200
    assert get(client, sid)["memory"] == ""


def test_skill_lines_are_validated_together_without_touching_skill_files(client, isolated_home):
    base = isolated_home / "skills" / "review"
    base.mkdir(parents=True)
    skill = "---\nname: review\ndescription: Review a change\n---\nBody\n"
    (base / "SKILL.md").write_text(skill)
    sid = create(client)
    data = get(client, sid)
    assert data["offered"] == [{"name": "review", "description": "Review a change"}]
    assert data["skills"] == []
    assert call(client, sid, action="skills", text=" /review \n\n/review")[0] == 200
    assert get(client, sid)["skills"] == ["review"]
    for invalid in ("/missing", "/review\n/../review", "/review /review", "review", None):
        assert call(client, sid, action="skills", text=invalid)[0] == 409
    assert get(client, sid)["skills"] == ["review"]
    assert call(client, sid, action="skills", text="")[0] == 200
    assert get(client, sid)["skills"] == [] and (base / "SKILL.md").read_text() == skill


def test_skills_preserve_temporarily_unavailable_names(client, isolated_home):
    sid = create(client)
    folder = client.hub.controller(sid).dir
    (folder / bot_panel.FILE).write_text(json.dumps({"skills": ["old"]}))
    assert get(client, sid)["skills"] == []
    assert call(client, sid, action="skills", text="")[0] == 200
    base = isolated_home / "skills" / "old"
    base.mkdir(parents=True)
    (base / "SKILL.md").write_text("---\nname: old\ndescription: A skill\n---\nBody\n")
    assert get(client, sid)["skills"] == ["old"]


def test_routine_task_summary_is_read_only_and_follows_scheduler_state(client):
    sid = create(client)
    empty = get(client, sid)["schedule"]
    assert empty == {"configured": False}
    hub = client.hub
    now = int(time.time())
    # A conversation started with the fake server has no trust issue: the project fixture is trusted.
    status, plan = client.request("/api/scheduler/save", {
        "session": sid, "revision": None, "kind": "delay", "interval": 300, "prompt": "继续检查", "confirm": True})
    assert status == 200, plan
    summary = get(client, sid)["schedule"]
    assert summary["configured"] and summary["state"] == "waiting" and summary["due"] > now
    assert summary["trigger"] == "delay" and summary["kind"] == "delay" and not summary["paused"]
    # reading the summary changed nothing about the plan, and the plan stays under the scheduler's own control
    assert hub.scheduler.store.get(sid)["revision"] == plan["plan"]["revision"]
    assert call(client, sid, action="pause")[0] == 409
    assert hub.scheduler.store.get(sid)["state"] == "waiting"
    hub.scheduler.api("pause", {"session": sid, "revision": plan["plan"]["revision"]})
    paused = get(client, sid)["schedule"]
    assert paused["configured"] and paused["paused"] and paused["due"] is None and paused["state"] == "paused"
    # Bot mode is independent of the schedule in both directions
    call(client, sid, action="set-enabled", enabled=True)
    assert hub.scheduler.store.get(sid)["state"] == "paused"
    call(client, sid, action="set-enabled", enabled=False)
    assert hub.scheduler.store.get(sid)["state"] == "paused"


def test_a_normal_conversation_still_uses_its_own_scheduled_tasks(client):
    sid = create(client)
    assert get(client, sid)["enabled"] is False
    status, result = client.request("/api/scheduler/save", {
        "session": sid, "revision": None, "kind": "delay", "interval": 300, "prompt": "普通对话也能用", "confirm": True})
    assert status == 200 and result["plan"]["sid"] == sid
    assert get(client, sid)["schedule"]["configured"] is True
