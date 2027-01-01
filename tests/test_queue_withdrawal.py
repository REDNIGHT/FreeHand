"""Withdrawing a queued follow-up must preserve messages with identical text and their images."""
from __future__ import annotations

from freehand import session
import test_server as api

client = api.client


def test_withdraw_a_deferred_message_by_id_keeps_its_identical_neighbor(client):
    session.set_trust(client.hub.cwd, True)
    sid = client.request("/api/sessions", {})[1]["id"]
    c = client.hub.controller(sid)
    c.busy = True
    first, second = b"first picture", b"second picture"
    try:
        c.send("same", [("first.png", first)], mode="queue")
        c.send("same", [("second.png", second)], mode="queue")
        queued = c.state()["queued_messages"]
        status, data = client.request(f"/api/sessions/{sid}/unqueue", {"queue_id": queued[0]["id"]})
        assert status == 200, data
        assert c.deferred == [("same", [("second.png", second)])]
        assert c.state()["queued_messages"] == [queued[1]]
        assert data["state"]["queued"] == ["same"]
        assert client.request(f"/api/sessions/{sid}/unqueue", {"queue_id": queued[1]["id"]})[0] == 200
        assert not c.deferred and not c.state()["queued_messages"]
    finally:
        c.busy = False


def test_queue_state_omits_recovery_files_until_the_selected_entry_is_withdrawn(client):
    session.set_trust(client.hub.cwd, True)
    c = client.hub.create(client.hub.cwd)
    files = [{"name": "note.txt", "text": "draft only", "size": 10}]
    text = "Read this\n\nnote.txt:\n```txt\ndraft only\n```"
    c.busy = True
    try:
        c.send(text, mode="queue", draft_files=files)
        entry, = c.state()["queued_messages"]
        assert entry["text"] == text and "draft_files" not in entry
        event = next(e for e in c.buffer if e["type"] == "queue_changed")
        assert event["state"]["queued_messages"] == [entry]
        receipt = c.unqueue(text, entry["id"])["returned"]
        assert receipt["files"] == files and receipt["texts"] == [text]
    finally:
        c.busy = False


def test_same_text_in_both_modes_withdraws_only_the_selected_message(client):
    session.set_trust(client.hub.cwd, True)
    c = client.hub.create(client.hub.cwd)
    at = f"/api/sessions/{c.dir.name}/unqueue"
    c.busy = True
    try:
        for i, mode in enumerate(["steer", "queue", "steer", "queue"]):
            c.send("same", [(f"{i}.png", b"\x89PNG\r\n\x1a\n" + bytes([i]))], mode=mode)
        first, second, third, last = c.state()["queued_messages"]
        # The agent can only take back the newest of two identical steers.
        assert client.request(at, {"queue_id": first["id"]})[0] == 409
        for entry in (second, third):
            assert client.request(at, {"queue_id": entry["id"]})[0] == 200
        assert client.request(at, {"queue_id": third["id"]})[0] == 409
        assert c.state()["queued_messages"] == [first, last]
        c.return_waiting()
        returned = c.buffer[-1]
        assert returned["texts"] == ["same", "same"]
        assert [image["name"] for image in returned["images"]] == ["0.png", "3.png"]
    finally:
        c.busy = False


def test_reject_more_than_eight_images_including_stored_pictures_before_queueing(client):
    session.set_trust(client.hub.cwd, True)
    c = client.hub.create(client.hub.cwd)
    at = f"/api/sessions/{c.dir.name}/message"
    upload = {"name": "shot.png", "data": "iVBORw0KGgo="}
    c.busy = True
    try:
        for count in (0, 5, 9):
            body = {"text": "look", "images": [upload] * count, "pictures": ["missing.png"] * (9 - count)}
            status, data = client.request(at, body)
            assert status == 400 and data["error"] == "Eight images at most"
        assert not c.state()["queued"]
        assert not (c.dir / ".state" / "queue").exists()
    finally:
        c.busy = False
