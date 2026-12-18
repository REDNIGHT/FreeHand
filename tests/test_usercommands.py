"""Slash commands that are messages: the person's own, the project's (when trusted), skills, /init and /review."""
from __future__ import annotations

import io
from rich.console import Console

from freehand import hooks, session, ui, usercommands
from freehand.runtime import agent as rt, auth


def test_commands_come_from_files_skills_and_freehand_and_expand_with_their_arguments(tmp_path, isolated_home):
    mine = auth.home() / "commands"
    mine.mkdir(parents=True)
    (mine / "fix-issue.md").write_text("---\ndescription: fix a GitHub issue\n---\nFix issue $ARGUMENTS, with a test.")
    (mine / "Bad Name.md").write_text("ignored")
    project = tmp_path / "proj"
    (project / ".freehand" / "commands").mkdir(parents=True)
    (project / ".freehand" / "commands" / "fix-issue.md").write_text("# The project's own\nFix it the project's way.")
    (project / ".agents" / "skills" / "deploy").mkdir(parents=True)
    (project / ".agents" / "skills" / "deploy" / "SKILL.md").write_text(
        "---\nname: deploy\ndescription: ship it\n---\nsteps")

    names = {c["name"]: c for c in usercommands.available(project, project=True, taken=["/review"])}
    assert set(names) == {"init", "fix-issue", "deploy"}                     # /review is taken; a bad name is not
    assert names["fix-issue"]["description"] == "The project's own"          # the project's replaces the person's
    expected = "# The project's own\nFix it the project's way.\n\n42"
    assert usercommands.expand(project, "/fix-issue 42", project=True) == expected
    assert usercommands.expand(project, "/fix-issue 42", project=False) == "Fix issue 42, with a test."
    assert "deploy/SKILL.md first" in usercommands.expand(project, "/deploy staging", project=True)
    assert usercommands.expand(project, "/deploy", project=False) is None   # an untrusted folder's skills stay out
    assert usercommands.expand(project, "/init", project=False).startswith("Look through this repository")
    assert "Do not change any file." in usercommands.expand(project, "/review", project=False)
    assert usercommands.expand(project, "/nothing here", project=False) is None


def test_personal_handoff_command_is_explicit_and_does_not_advertise_a_skill(tmp_path, isolated_home):
    name = "worktree-task"
    assert usercommands.expand(tmp_path, f"/{name}") is None
    commands = isolated_home / "commands"
    commands.mkdir(parents=True)
    (commands / f"{name}.md").write_text(
        "---\ndescription: Hand off a plan\n---\nSend the agreed plan. $ARGUMENTS", encoding="utf-8")
    listed = [c for c in usercommands.available(tmp_path) if c["name"] == name]
    assert [c["kind"] for c in listed] == ["file"]
    assert usercommands.expand(tmp_path, f"/{name} Only the prototype.") == "Send the agreed plan. Only the prototype."
    assert usercommands.expand(tmp_path, f"/{name}") == "Send the agreed plan."
    assert not session.skills(tmp_path)
    block = session.context_block(tmp_path)
    assert name not in block and "Send the agreed plan" not in block


def test_run_headless_uses_session_workdir_for_hooks_renderer_and_commands(tmp_path, isolated_home, monkeypatch):
    project = tmp_path / "proj"
    (project / ".freehand" / "commands").mkdir(parents=True)
    (project / ".freehand" / "commands" / "greet.md").write_text("Say hello to $ARGUMENTS", encoding="utf-8")
    session.set_trust(project, True)
    session_dir = session.create(project, interactive=False)
    seen: dict[str, object] = {}
    monkeypatch.setattr(hooks, "attach", lambda ag, sdir, wd: seen.setdefault("hook_cwd", wd))
    monkeypatch.setattr(session, "credentials_problem", lambda cfg: None)
    monkeypatch.setattr(
        rt.Agent,
        "submit",
        lambda self, text, images=None, **_: (seen.setdefault("submitted", text), ("replied", "ok"))[1],
    )
    rc, summary = ui.run_headless(session_dir, console=Console(file=io.StringIO()), message="/greet world")
    assert rc == 0 and summary == "ok"
    assert seen["hook_cwd"] == project
    assert seen["submitted"] == "Say hello to world"
