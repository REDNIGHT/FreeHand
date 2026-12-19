"""Slash commands that are messages, with arguments at `$ARGUMENTS` or after the message.

Packaged Markdown commands are defaults. Skills, personal command files and trusted project command files
can replace them, in that order. A file's `description` front matter is shown in the `/` menu.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from freehand import session
from freehand.runtime import auth

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
BUILTIN_DIR = Path(__file__).resolve().with_name("commands")


def command_dirs(cwd: Path, project: bool = True) -> list[Path]:
    dirs = [auth.home() / "commands"]
    if project:
        cwd = cwd.resolve()
        for base in dict.fromkeys([session.git_root(cwd) or cwd, cwd]):
            dirs.append(base / ".freehand" / "commands")
    return dirs


def _files(root: Path, kind: str) -> dict[str, dict[str, str]]:
    found = {}
    for f in sorted(root.glob("*.md")) if root.is_dir() else []:
        name = f.stem.lower()
        if not NAME.fullmatch(name):
            continue
        try:
            text = f.read_text(encoding="utf-8", errors="replace")[:20000]
        except OSError:
            continue
        about = session.front_matter(text).get("description") or _first_line(text)
        found[name] = {"name": name, "description": " ".join(about.split())[:200], "kind": kind, "path": str(f)}
    return found


def available(cwd: Path, project: bool = True, taken: Any = ()) -> list[dict[str, str]]:
    """Each command: name (without the /), description, kind ("builtin", "file" or "skill") and, for a file or a
    skill, its path. Names in *taken* (Freehand's own commands) are left out: those keep their meaning."""
    found = _files(BUILTIN_DIR, "builtin")
    for skill in session.skills(cwd, project):
        name = skill["name"].lower()
        if NAME.fullmatch(name):
            found[name] = {"name": name, "description": skill["description"][:200] or "a skill",
                           "kind": "skill", "path": skill["path"]}
    for root in command_dirs(cwd, project):
        found.update(_files(root, "file"))
    gone = {str(t).lstrip("/") for t in taken}
    return sorted((c for c in found.values() if c["name"] not in gone), key=lambda c: c["name"])


def expand(cwd: Path, text: str, project: bool = True, taken: Any = ()) -> str | None:
    """The message a `/name words` stands for, or None when no such command is here."""
    parts = text.strip().split(maxsplit=1)
    if not parts or not parts[0].startswith("/"):
        return None
    name = parts[0][1:].lower()
    args = parts[1] if len(parts) > 1 else ""
    command = next((c for c in available(cwd, project, taken) if c["name"] == name), None)
    if command is None:
        return None
    if command["kind"] == "skill":
        body = f"Use the `{name}` skill: read {command['path']} first and follow it.\n\n$ARGUMENTS"
    else:
        try:
            template = Path(command["path"]).read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
        body = _without_front_matter(template)
        if command["kind"] == "builtin":
            # Keep the original single-paragraph prompts byte-for-byte despite wrapping in the source files.
            if session.front_matter(template).get("fold") == "true":
                body = " ".join(body.strip().splitlines())
            if "$FREEHAND_CLI" in body:
                body = body.replace("$FREEHAND_CLI", session.own_command())
    if "$ARGUMENTS" in body:
        body = body.replace("$ARGUMENTS", args)
    elif args:
        body = body.rstrip() + "\n\n" + args
    return body.strip()


def _without_front_matter(text: str) -> str:
    lines = text.splitlines()
    if lines and lines[0].strip() == "---":
        for i, line in enumerate(lines[1:], 1):
            if line.strip() == "---":
                return "\n".join(lines[i + 1:])
    return text


def _first_line(text: str) -> str:
    for line in _without_front_matter(text).splitlines():
        if line.strip():
            return line.strip().lstrip("#").strip()
    return ""
