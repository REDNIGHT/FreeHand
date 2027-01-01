"""The header's Git action, worktree conversations, project scripts and putting single files back: all started by
the person, offline, with no model call."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import threading
from types import SimpleNamespace

import pytest

from freehand import gitflow, hooks, session
from freehand.runtime import osutil
from freehand.snapshots import SnapshotError
from repl_driver import wait_until
from test_server import Client
from test_workbench import checkout_review, create, get, git, git_review, post


@pytest.fixture()
def client(tmp_path):
    c = Client(tmp_path / "project")
    session.set_trust(c.hub.cwd, True)
    yield c
    c.close()


def repo(cwd: Path, remote: Path | None = None) -> None:
    git(cwd, "init", "-b", "main")
    git(cwd, "config", "user.name", "Test")
    git(cwd, "config", "user.email", "test@example.invalid")
    git(cwd, "config", "commit.gpgsign", "false")
    (cwd / "a.txt").write_text("one\n")
    git(cwd, "add", ".")
    git(cwd, "commit", "-m", "initial")
    if remote:
        remote.mkdir()
        git(remote, "init", "--bare", "-b", "main")
        git(cwd, "remote", "add", "origin", str(remote))
        git(cwd, "push", "-u", "origin", "main")


def many_branches(cwd: Path, count: int = 205) -> list[str]:
    repo(cwd)
    head = git(cwd, "rev-parse", "HEAD").strip()
    branches = [f"feature/{i:03d}" for i in range(count)]
    subprocess.run(["git", "update-ref", "--stdin"], cwd=cwd,
                   input="".join(f"create refs/heads/{branch} {head}\n" for branch in branches).encode(),
                   capture_output=True, check=True)        # bytes: text mode would send git \r\n on Windows
    git(cwd, "switch", branches[0])
    return [*branches, "main"]


def test_summary_lists_every_local_branch_even_beyond_two_hundred(client):
    branches = many_branches(client.hub.cwd)
    status, summary = get(client, "git-summary", folder=str(client.hub.cwd), pr="0")
    assert status == 200
    assert summary["branch"] == "feature/000"
    assert summary["branches"] == branches


@pytest.mark.parametrize("state, expected", [
    ({"repo": False}, None),
    ({"branch": "", "changes": 1}, None),
    ({"changes": 2, "remote": ""}, "commit"),
    ({"changes": 2, "behind": 1}, "commit"),
    ({"changes": 2, "branch": "main"}, "commit-push"),
    ({"changes": 2, "branch": "feature"}, "commit-push-pr"),
    ({"changes": 2, "branch": "feature", "pr": {"state": "OPEN"}}, "commit-push"),
    ({"behind": 3}, "pull"),
    ({"behind": 3, "ahead": 1}, None),
    ({"ahead": 1, "branch": "main"}, "push"),
    ({"ahead": 1, "branch": "feature"}, "push-pr"),
    ({"branch": "feature", "pr": {"state": "OPEN"}}, "view-pr"),
    ({"branch": "feature"}, "pr"),
    ({"branch": "main"}, None),
])
def test_the_quick_action_follows_the_branch(state, expected):
    base = {"repo": True, "branch": "feature", "changes": 0, "remote": "origin", "upstream": "origin/x",
            "ahead": 0, "behind": 0, "default": "main", "pr": None}
    found = gitflow.quick_action({**base, **state})
    assert found["action"] == expected and found["label"]
    assert expected or found["hint"]


def test_web_addresses_of_remotes():
    assert gitflow.web_url("git@github.com:me/proj.git") == "https://github.com/me/proj"
    assert gitflow.web_url("https://github.com/me/proj.git") == "https://github.com/me/proj"
    assert gitflow.web_url("ssh://git@gitlab.example.com:22/team/proj.git") == "https://gitlab.example.com/team/proj"
    assert gitflow.web_url("/some/local/path") is None


def test_commit_and_push_from_the_header_and_the_pr_page_without_gh(client, tmp_path, monkeypatch):
    monkeypatch.setattr(gitflow.shutil, "which", lambda name: None if name == "gh" else "/usr/bin/" + name)
    cwd = client.hub.cwd
    repo(cwd, tmp_path / "remote.git")
    git(cwd, "remote", "set-url", "--push", "origin", str(tmp_path / "remote.git"))
    sid = create(client)
    (cwd / "b.txt").write_text("two\n")
    status, s = get(client, "git-summary", sid)
    assert status == 200 and s["branch"] == "main" and s["changes"] == 1 and s["changed"] == ["b.txt"]
    assert s["quick"]["action"] == "commit-push"
    assert post(client, "git", sid, action="commit-push", message="add b")[0] == 400      # a push is confirmed
    status, done = post(client, "git", sid, action="commit-push", message="add b", **git_review(client, sid))
    assert status == 200, done
    assert "add b" in git(tmp_path / "remote.git", "log", "--format=%s", "-1")
    git(cwd, "switch", "-c", "feature")
    (cwd / "c.txt").write_text("three\n")
    s = get(client, "git-summary", sid)[1]
    assert s["quick"]["action"] == "commit-push-pr"
    git(cwd, "remote", "set-url", "origin", "git@github.com:me/proj.git")
    git(cwd, "remote", "set-url", "--push", "origin", str(tmp_path / "remote.git"))
    status, pr = post(client, "git", sid, action="create-pr", message="add c", **git_review(client, sid))
    assert status == 200, pr
    assert pr["url"] == "https://github.com/me/proj/compare/main...feature?expand=1" and not pr["created"]
    assert "feature" in git(tmp_path / "remote.git", "branch")


def worktree_controller(client, branch):
    root = client.hub.cwd
    work = gitflow.new_worktree(root, branch)
    folder = session.create(work, interactive=True, web=True, worktree={"project": root, "branch": branch})
    return client.hub.controller(folder.name)


def test_a_conversation_in_a_worktree_is_listed_under_its_project_and_merges_back(client, monkeypatch):
    cwd = client.hub.cwd
    repo(cwd)
    sid = worktree_controller(client, "fh/task").dir.name
    info = session.info(session.sessions_dir() / sid)
    work = Path(info["cwd"])
    assert info["project"] == str(cwd) and info["worktree"]["branch"] == "fh/task" and work != cwd
    assert git(work, "branch", "--show-current").strip() == "fh/task"
    assert client.hub.controller(sid).agent.cfg.get("project_instructions") is True     # the project is trusted
    with pytest.raises(ValueError, match="already exists"):
        gitflow.new_worktree(cwd, "fh/task")
    (work / "a.txt").write_text("from the worktree\n")
    s = get(client, "git-summary", sid)[1]
    assert s["worktree"] and s["main"] == str(cwd.resolve())
    with monkeypatch.context() as patch:
        def duplicate(*_):
            raise AssertionError("The Worktrees tab already has the primary checkout")
        patch.setattr(gitflow, "main_worktree", duplicate)
        status, page = get(client, "git-summary", sid, cwd=work, tab="Worktrees")
        assert status == 200 and page["worktree"] and page["main"] == s["main"]
    status, refused = post(client, "git", sid, action="merge-back", **git_review(client, sid))
    assert status == 409 and "Commit the worktree" in refused["error"]
    git(work, "commit", "-am", "work")
    status, merged = post(client, "git", sid, action="merge-back", **git_review(client, sid))
    assert status == 200 and merged["into"] == "main", merged
    assert (cwd / "a.txt").read_text() == "from the worktree\n"
    listed = {**session.info(session.sessions_dir() / sid), "has_messages": True}
    projects = client.hub.projects(None, found=[listed])
    assert [(p["path"], [r["branch"] for r in p["sessions"]]) for p in projects] == [(str(cwd), ["fh/task"])]


def test_project_scripts_are_the_persons_and_run_in_a_terminal(client):
    cwd = client.hub.cwd
    status, saved = post(client, "scripts", None, folder=str(cwd),
                         items=[{"name": "Say hi", "command": "printf 'hi-%s\\n' there", "setup": True}])
    assert status == 200 and "setup" not in saved["items"][0]
    assert post(client, "scripts", None, folder="/")[0] == 404                  # only a project of the sidebar
    assert post(client, "scripts", None, folder=str(cwd), items=[{"name": "x", "command": "a\nb"}])[0] == 400
    sid = create(client)
    assert get(client, "scripts", sid)[1]["items"][0]["name"] == "Say hi"
    assert session.load_settings()["project_scripts"][str(cwd)][0]["command"] == "printf 'hi-%s\\n' there"
    status, term = post(client, "terminal", sid, action="start", command="printf 'hi-%s\\n' there", name="Say hi")
    assert status == 200 and term["name"] == "Say hi"

    def output():
        return get(client, "terminals", sid, id=term["id"])[1]["items"][0]["output"]
    wait_until(lambda: "hi-there" in output(), what="the script's output")
    post(client, "terminal", sid, action="close", id=term["id"])


def test_one_file_is_put_back_and_the_rest_stay(client):
    sid = create(client)
    c = client.hub.controller(sid)
    (c.cwd / "keep.txt").write_text("before")
    (c.cwd / "back.txt").write_text("before")
    commit = c.snaps.checkpoint("turn A")
    (c.cwd / "keep.txt").write_text("after")
    (c.cwd / "back.txt").write_text("after")
    (c.cwd / "new.txt").write_text("made")
    c.report_changes(commit)
    status, done = client.request(f"/api/sessions/{sid}/revert-files", {"paths": ["back.txt", "new.txt"]})
    assert status == 200, done
    assert sorted(f["path"] for f in done["files"]) == ["back.txt", "new.txt"]
    assert (c.cwd / "back.txt").read_text() == "before" and not (c.cwd / "new.txt").exists()
    assert (c.cwd / "keep.txt").read_text() == "after"
    assert any("back.txt" in n for n in c.agent.notes)
    assert [f["path"] for f in client.request(f"/api/sessions/{sid}/changes")[1]["files"]] == ["keep.txt"]


def test_an_unreadable_checkpoint_is_explained_not_dumped(client, monkeypatch):
    from freehand.snapshots import Snapshots
    sid = create(client)
    c = client.hub.controller(sid)
    c.snaps.checkpoint("turn")

    def broken(*args, **kwargs):
        raise SnapshotError("fatal: bad object 1234")
    monkeypatch.setattr(Snapshots, "diff", broken)
    status, data = client.request(f"/api/sessions/{sid}/changes")
    assert status == 409 and "ControlError" not in data["error"] and "Git panel" in data["error"]
    assert "bad object" in data["detail"]


def test_push_rejects_leading_dash_branch_name(client):
    from freehand.workbench import WorkbenchError
    cwd = client.hub.cwd
    repo(cwd)
    evil = cwd / "evil.sh"
    evil.write_text("#!/bin/sh\ntouch PWNED_BY_GITFLOW_PUSH\n")
    evil.chmod(0o755)
    # Windows cannot store a ref with a path component ending in a dot.
    ref = "refs/heads/--example" if os.name == "nt" else "refs/heads/--receive-pack=./evil.sh"
    git(cwd, "update-ref", ref, "HEAD")
    git(cwd, "symbolic-ref", "HEAD", ref)
    git(cwd, "remote", "add", "origin", ".")

    with pytest.raises(WorkbenchError, match="Invalid branch name"):
        gitflow.push(cwd, review={})
    assert not (cwd / "PWNED_BY_GITFLOW_PUSH").exists()

    sid = create(client)
    status, data = post(client, "git", sid, action="push", upstream="origin", **git_review(client, sid))
    assert status == 400 and "Invalid branch name" in data["error"]
    assert not (cwd / "PWNED_BY_GITFLOW_PUSH").exists()


def linked(client):
    cwd = client.hub.cwd
    repo(cwd)
    target = cwd.parent / "linked 中文"
    git(cwd, "worktree", "add", "-b", "feature/native", str(target))
    return cwd, target, create(client)


def switch(client, sid, source, target, branch="feature/native"):
    return post(client, "switch-worktree", sid, path=str(target), branch=branch, **{"from": str(source)})


@pytest.mark.parametrize("location", ["cwd", "workdir", "terminal"])
def test_remove_worktree_checks_subfolders(client, tmp_path, location):
    main, target, sid = linked(client)
    nested = target / "src" / "child"
    nested.mkdir(parents=True)
    alias = tmp_path / "alias"
    alias.symlink_to(nested, target_is_directory=True)
    if location == "cwd":
        d = session.create(alias, interactive=True)
        session.set_flag(d, "archived", True)
    elif location == "workdir":
        d = session.create(main, interactive=False)
        config = d / "config.json"
        session._atomic_write_json(config, dict(json.loads(config.read_text()), workdir=str(alias)))
    else:
        client.hub.workbench.terminals["child"] = SimpleNamespace(cwd=alias, process=SimpleNamespace(poll=lambda: None))
    try:
        status, _ = post(client, "git", sid, action="worktree-remove", path=str(target), confirm=True)
        assert status == 409 and nested.is_dir()
        assert str(target) in git(main, "worktree", "list", "--porcelain")
    finally:
        client.hub.workbench.terminals.pop("child", None)


def test_remove_worktree_ignores_similar_sibling_name(client):
    _, target, sid = linked(client)
    sibling = target.with_name(target.name + "-copy")
    sibling.mkdir()
    session.create(sibling, interactive=True)
    assert post(client, "git", sid, action="worktree-remove", path=str(target), confirm=True)[0] == 200
    assert sibling.is_dir() and not target.exists()


@pytest.mark.parametrize("location", ["root", "subfolder", "session-lock"])
def test_merge_back_allows_busy_clean_main(client, location):
    main, target, sid = linked(client)
    session.set_trust(target, True)
    source = client.hub.create(target)
    (target / "a.txt").write_text("from linked\n")
    git(target, "commit", "-am", "work")
    before = git(main, "rev-parse", "HEAD")
    owner = client.hub.controller(sid)
    if location == "subfolder":
        child = main / "src"
        child.mkdir()
        session.set_trust(child, True)
        owner = client.hub.create(child)

    def merge():
        return post(client, "git", source.dir.name, action="merge-back", **git_review(client, source.dir.name))

    if location == "session-lock":
        if not osutil.can_lock():
            pytest.skip("requires file locking")
        with owner.session_lock():
            assert merge()[0] == 200
    else:
        owner.busy = True
        try:
            assert merge()[0] == 200
        finally:
            owner.busy = False
    assert git(main, "rev-parse", "HEAD") != before
    assert (main / "a.txt").read_text() == "from linked\n"


def test_move_only_one_conversation_between_existing_worktrees(client):
    cwd, target, sid = linked(client)
    other = create(client)
    c = client.hub.controller(sid)
    c.agent.add_user_context("Keep this conversation")
    c.mine()
    before = (c.dir / "transcript.json").read_bytes()
    events = []
    c.listeners.append(events.append)
    (cwd / "a.txt").write_text("uncommitted")
    info = get(client, "checkout-picker", sid, cwd=cwd, picker="trees")[1]
    assert info["worktrees"] == [{"path": str(target), "branch": "feature/native"}]
    status, data = switch(client, sid, cwd, target)
    assert status == 200, data
    assert data["state"]["cwd"] == str(target) and data["state"]["project"] == str(cwd)
    assert events[-1]["type"] == "worktree" and events[-1]["state"]["cwd"] == str(target)
    assert session.info(c.dir)["worktree"]["branch"] == "feature/native"
    assert c.agent.cfg["workdir"] == str(target)
    assert str(target) in c.agent.tool_bash({"command": "pwd", "timeout_s": 5}, 1)
    assert c.shell("pwd", share=False)["output"].strip() == str(target)
    assert post(client, "git", sid, action="branch", branch="wrong-tree", expected_cwd=info["cwd"])[0] == 409
    status = get(client, "git", sid)[1]
    assert status["branch"] == "feature/native" and status["cwd"] == str(target)
    assert get(client, "git", other)[1]["branch"] == "main"
    assert (cwd / "a.txt").read_text() == "uncommitted"
    assert (c.dir / "transcript.json").read_bytes() == before
    assert switch(client, sid, cwd, target)[0] == 409
    c.closed = True
    client.hub.controllers.pop(sid)
    resumed = client.hub.controller(sid)
    assert resumed.cwd == target and resumed.agent.cfg["workdir"] == str(target)
    assert resumed.snaps.workdir == target
    assert post(client, "terminal", sid, action="start")[0] == 200
    term = next(t for t in client.hub.workbench.terminals.values() if t.owner == sid)
    assert Path(term.cwd) == target
    assert switch(client, sid, target, cwd, "main")[0] == 409
    assert post(client, "terminal", sid, action="close", id=term.id)[0] == 200
    assert switch(client, sid, target, cwd, "main")[0] == 200
    assert "worktree" not in session.info(c.dir)


def test_switch_refuses_busy_foreign_or_obsolete_worktrees(client, tmp_path):
    cwd, target, sid = linked(client)
    c = client.hub.controller(sid)
    c.busy = True
    assert switch(client, sid, cwd, target)[0] == 409
    c.busy = False
    c.shell_proc = []
    assert switch(client, sid, cwd, target)[0] == 409
    c.shell_proc = None
    c._last_snap = threading.Event()
    assert switch(client, sid, cwd, target)[0] == 409
    c._last_snap.set()
    with c.agent._session_lock():
        assert switch(client, sid, cwd, target)[0] == 409
    other = tmp_path / "unrelated"
    other.mkdir()
    repo(other)
    assert switch(client, sid, cwd, other, "main")[0] == 409
    assert switch(client, sid, cwd, cwd, "main")[0] == 409
    target.rename(tmp_path / "moved")
    assert switch(client, sid, cwd, target)[0] == 409
    target.mkdir()
    repo(target)
    assert switch(client, sid, cwd, target)[0] == 409
    assert c.cwd == cwd and c.agent.cfg["workdir"] == str(cwd)


def test_switch_to_detached_worktree_rebinds_hooks_without_restarting(client, monkeypatch):
    cwd, target, sid = linked(client)
    c = client.hub.controller(sid)
    git(target, "switch", "--detach")
    menu = get(client, "checkout-picker", sid, cwd=cwd, picker="trees")[1]
    assert menu["worktrees"] == [{"path": str(target), "branch": ""}]
    events = []

    def record(event, payload, cwd, *, blocking):
        events.append((event, payload["cwd"], cwd))

    monkeypatch.setattr(hooks, "run_event", record)
    assert switch(client, sid, cwd, target, "")[0] == 200
    assert str(target) in c.agent.tool_bash({"command": "pwd", "timeout_s": 5}, 1)
    assert events == [(event, str(target), target) for event in ("pre_bash", "post_bash")]
    assert switch(client, sid, target, cwd, "main")[0] == 200


def test_switch_keeps_undo_scoped_to_each_worktree(client):
    cwd, target, sid = linked(client)
    c = client.hub.controller(sid)
    first = c.snaps.checkpoint("main change")
    (cwd / "a.txt").write_text("main changed")
    c.report_changes(first)
    c.mine()  # These changes are local, as at the end of a real turn, not a different process taking the lock.
    # Existing installations have untagged checkpoints.
    entries = c.snaps.entries()
    entries[0].pop("workdir", None)
    session._atomic_write_json(c.snaps.index, entries)
    assert switch(client, sid, cwd, target)[0] == 200
    undo = f"/api/sessions/{sid}/undo"
    assert client.request(undo, {"commit": first})[0] == 409
    with pytest.raises(SnapshotError, match="another worktree"):
        c.snaps.restore_to(first, force=True)
    second = c.snaps.checkpoint("linked change")
    (target / "a.txt").write_text("linked changed")
    c.report_changes(second)
    c.mine()
    assert client.request(undo, {"expected_cwd": str(cwd), "commit": second})[0] == 409
    assert (target / "a.txt").read_text() == "linked changed"
    assert switch(client, sid, target, cwd, "main")[0] == 200
    assert client.request(undo, {"commit": first})[0] == 200
    assert (cwd / "a.txt").read_text() == "one\n" and (target / "a.txt").read_text() == "linked changed"
    assert switch(client, sid, cwd, target)[0] == 200
    assert client.request(undo, {"commit": second})[0] == 200
    assert (target / "a.txt").read_text() == "one\n"


def test_switch_rolls_back_configuration_if_metadata_write_fails(client, monkeypatch):
    cwd, target, sid = linked(client)
    c = client.hub.controller(sid)
    write = session._atomic_write_json

    def fail_metadata(path, data):
        if path.name == "session.json":
            raise OSError("Cannot write metadata")
        write(path, data)

    monkeypatch.setattr(session, "_atomic_write_json", fail_metadata)
    assert switch(client, sid, cwd, target)[0] == 409
    assert c.cwd == c.snaps.workdir == cwd
    assert c.agent.cfg["workdir"] == session.info(c.dir)["cwd"] == str(cwd)
    c.agent.load_config()
    assert c.agent.cfg["workdir"] == str(cwd)


def test_file_revert_refuses_a_directory_before_touching_any_selected_file(client):
    sid = create(client)
    c = client.hub.controller(sid)
    notes = c.cwd / "notes"
    notes.write_text("original")
    commit = c.snaps.checkpoint("remove notes")
    notes.unlink()
    c.report_changes(commit)
    notes.mkdir()
    (notes / "mine.txt").write_text("mine")
    other = c.cwd / "a.txt"
    other.write_text("keep")
    status, data = client.request(f"/api/sessions/{sid}/revert-files", {"paths": ["a.txt", "notes"]})
    assert status == 409 and "notes" in data["error"]
    assert other.read_text() == "keep" and (notes / "mine.txt").read_text() == "mine"
    assert not c.agent.notes


def test_file_revert_recovery_is_bound_to_the_selection_and_preserves_new_edits(client):
    sid = create(client)
    c = client.hub.controller(sid)
    base = f"/api/sessions/{sid}"
    a, b = c.cwd / "a.txt", c.cwd / "b.txt"
    a.write_text("original")
    commit = c.snaps.checkpoint("edit files")
    a.write_text("agent")
    c.report_changes(commit)
    a.write_text("manual")
    b.write_text("personal")
    first = client.request(base + "/revert-files", {"paths": [a.name]})[1]["recovery"]
    second = client.request(base + "/revert-files", {"paths": [b.name]})[1]["recovery"]
    assert a.read_text() == "original" and not b.exists()
    assert client.request(base + "/put-back", {"recovery": first})[0] == 200
    assert a.read_text() == "manual" and not b.exists()
    assert client.request(base + "/put-back", {"recovery": first})[0] == 409
    b.write_text("newer")
    assert client.request(base + "/put-back", {"recovery": second})[0] == 409
    assert b.read_text() == "newer"


def test_file_revert_refuses_a_stale_confirmation(client):
    sid = create(client)
    c = client.hub.controller(sid)
    base = f"/api/sessions/{sid}"
    path = c.cwd / "notes.txt"
    commit = c.snaps.checkpoint("add notes")
    path.write_text("shown")
    c.report_changes(commit)
    preview = client.request(base + "/changes")[1]
    body = {"paths": [path.name], "commit": preview["commit"], "to": preview["to"]}
    path.write_text("newer")
    assert client.request(base + "/revert-files", body)[0] == 409
    assert path.read_text() == "newer"
    path.write_text("shown")
    c.snaps.checkpoint("new turn")
    assert client.request(base + "/revert-files", body)[0] == 409
    assert path.read_text() == "shown"


def test_file_recovery_never_replaces_a_new_directory(client):
    sid = create(client)
    c = client.hub.controller(sid)
    base = f"/api/sessions/{sid}"
    path = c.cwd / "notes"
    commit = c.snaps.checkpoint("add notes")
    path.write_text("new")
    c.report_changes(commit)
    recovery = client.request(base + "/revert-files", {"paths": [path.name]})[1]["recovery"]
    path.mkdir()
    (path / "mine.txt").write_text("keep")
    assert client.request(base + "/put-back", {"recovery": recovery})[0] == 409
    assert (path / "mine.txt").read_text() == "keep"


def test_file_recovery_cannot_follow_a_conversation_to_another_worktree(client):
    source, target, sid = linked(client)
    c = client.hub.controller(sid)
    c.snaps.checkpoint('add notes')
    (source / 'notes.md').write_text('source notes')
    base = f'/api/sessions/{sid}'
    status, result = client.request(base + '/revert-files', {'paths': ['notes.md']})
    assert status == 200 and not (source / 'notes.md').exists()
    assert switch(client, sid, source, target)[0] == 200
    recovery = {'recovery': result['recovery']}
    assert client.request(base + '/put-back', {**recovery, 'expected_cwd': str(source)})[0] == 409
    assert client.request(base + '/put-back', recovery)[0] == 409
    assert not (target / 'notes.md').exists() and not (source / 'notes.md').exists()


@pytest.mark.parametrize("push_default, into", [(None, "feature"), ("upstream", "main")])
def test_a_branch_started_from_origin_main_is_not_pushed_onto_main(tmp_path, push_default, into):
    work, remote = tmp_path / "work", tmp_path / "remote.git"
    work.mkdir()
    repo(work, remote)
    git(work, "switch", "-c", "feature", "--track", "origin/main")
    if push_default:
        git(work, "config", "push.default", push_default)
    (work / "a.txt").write_text("two\n")
    git(work, "commit", "-am", "feature work")
    shown = gitflow.summary(work, pr=False)
    assert shown["push_to"] == f"origin/{into}"
    gitflow.push(work, review=checkout_review(shown))
    assert git(remote, "log", "-1", "--format=%s", into).strip() == "feature work"
    assert git(work, "rev-parse", "--abbrev-ref", "@{upstream}").strip() == f"origin/{into}"
    if into == "feature":
        assert git(remote, "log", "-1", "--format=%s", "main").strip() == "initial"


@pytest.mark.parametrize('flag', ['--assume-unchanged', '--skip-worktree'])
def test_panel_remove_checks_hidden_tracked_changes(client, flag):
    main, target, sid = linked(client)
    git(target, 'update-index', flag, 'a.txt')
    path = target / 'a.txt'
    path.write_bytes(b'uncommitted\0bytes')
    assert not git(target, 'status', '--porcelain')
    code, _ = post(client, 'git', sid, action='worktree-remove', path=str(target), confirm=True)
    assert code == 409 and path.read_bytes() == b'uncommitted\0bytes'
    assert str(target) in git(main, 'worktree', 'list', '--porcelain')


def test_panel_remove_still_allows_ignored_files(client):
    main, target, sid = linked(client)
    (main / '.git/info/exclude').write_text('ignored\n')
    (target / 'ignored').write_text('cache')
    args = dict(action='worktree-remove', path=str(target), confirm=True)
    (target / 'untracked').touch()
    assert post(client, 'git', sid, **args)[0] == 409 and target.exists()
    (target / 'untracked').unlink()
    assert post(client, 'git', sid, **args)[0] == 200 and not target.exists()
    assert git(main, 'show', 'feature/native:a.txt') == 'one\n'
    assert client.request('/api/sessions', {'cwd': str(target)})[0] == 400


def test_panel_remove_serializes_another_services_binding(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from freehand import checkout_guard, workbench

    main, target, sid = linked(client)
    peer = Client(main)
    session.set_trust(target, True)
    entered, binding, release = threading.Event(), threading.Event(), threading.Event()
    run, publish = workbench.git, checkout_guard.publication

    def pause(cwd, *args, **kwargs):
        if args[:2] == ('worktree', 'remove'):
            entered.set()
            assert release.wait(10)
        return run(cwd, *args, **kwargs)

    def observe(*, blocking=True):
        if blocking:
            binding.set()
        return publish(blocking=blocking)

    monkeypatch.setattr(workbench, 'git', pause)
    monkeypatch.setattr(checkout_guard, 'publication', observe)
    try:
        with ThreadPoolExecutor(2) as pool:
            removal = pool.submit(post, client, 'git', sid, action='worktree-remove', path=str(target), confirm=True)
            assert entered.wait(5)
            creating = pool.submit(peer.request, '/api/sessions', {'cwd': str(target)})
            try:
                assert binding.wait(5)
            finally:
                release.set()
            assert removal.result()[0] == 200
            assert creating.result()[0] != 200
        assert not target.exists() and all(s['cwd'] != str(target) for s in workbench.all_records())
    finally:
        peer.close()


def test_failed_worktree_add_releases_its_empty_folder_for_retry(client):
    root = client.hub.cwd
    repo(root)
    git(root, 'branch', 'parent')
    sid = create(client)
    source = get(client, 'worktree-source', sid, cwd=root)[1]
    args = dict(action='worktree-add', directory='new-folder', expected_cwd=str(root),
                expected_branch=source['branch'], expected_node=source['node'])
    assert post(client, 'git', sid, branch='parent/name', **args)[0] == 409
    code, result = post(client, 'git', sid, branch='valid-name', **args)
    assert code == 200, result
    tree = Path(result['path'])
    assert tree.name == 'new-folder' and git(tree, 'branch', '--show-current').strip() == 'valid-name'


@pytest.mark.parametrize('case', ['existing', 'replaced', 'nonempty', 'registered'])
def test_failed_worktree_add_preserves_unowned_or_used_folder(client, monkeypatch, case):
    from freehand import checkout_guard, workbench

    root = client.hub.cwd
    repo(root)
    target = checkout_guard.worktree_base(root, 'git') / 'folder'
    if case == 'existing':
        target.mkdir(parents=True)

    def fail(*args, **kwargs):
        if case == 'replaced':
            target.rename(target.with_name('old'))
            target.mkdir()
        elif case == 'nonempty':
            (target / 'keep').touch()
        elif case == 'registered':
            git(root, 'worktree', 'add', '-b', 'partial', str(target))
            (target / 'a.txt').unlink()
            (target / '.git').unlink()
        raise workbench.WorkbenchError('failed to add', 409)

    monkeypatch.setattr(gitflow, 'git', fail)
    with pytest.raises(workbench.WorkbenchError):
        gitflow.add_worktree(root, 'topic', '', prefer_name=True, directory='folder')
    assert target.is_dir()
    if case == 'nonempty':
        assert (target / 'keep').is_file()
