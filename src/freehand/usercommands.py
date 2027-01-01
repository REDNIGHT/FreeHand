"""Slash commands that are messages, with arguments at `$ARGUMENTS` or after the message.

Packaged Markdown commands are defaults. Skills, personal command files and trusted project command files
can replace them, in that order. A file's `description` front matter is shown in the `/` menu.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from freehand import attachments, net_skills, session
from freehand.runtime import auth

# the page's own slash commands: a command file or skill of the same name does not take their place
PAGE_COMMANDS = ("new", "model", "effort", "diff", "undo", "rewind", "context", "rename", "export", "copy", "mcp",
                 "skills", "login", "settings", "help", "pin", "archive", "add-dir", "remove-dir")
NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,39}")
BUILTIN_DIR = Path(__file__).resolve().with_name("commands")


def command_dirs(cwd: Path, project: bool = True) -> list[Path]:
    dirs = [auth.home() / "commands"]
    if project:
        cwd = cwd.resolve()
        for base in dict.fromkeys([Path(session.project_key(cwd)), cwd]):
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


def available(cwd: Path, project: bool = True, taken: Any = (), *,
              for_model: bool = False) -> list[dict[str, str]]:
    """Each command: name (without the /), description, kind ("builtin", "file" or "skill") and, for a file or a
    skill, its path. Names in *taken* (Freehand's own commands) are left out: those keep their meaning."""
    found = _files(BUILTIN_DIR, "builtin")
    for skill in session.skills(cwd, project):
        name = skill["name"].lower()
        if not NAME.fullmatch(name):
            continue
        if for_model and not skill["model_invocation"]:
            # A manual-only skill still owns the name, until a command file overrides it.
            found.pop(name, None)
        else:
            found[name] = {"name": name, "description": skill["description"][:200] or "a skill",
                           "kind": "skill", "path": skill["path"]}
    for root in command_dirs(cwd, project):
        found.update(_files(root, "file"))
    gone = {str(t).lstrip("/") for t in taken}
    return sorted((c for c in found.values() if c["name"] not in gone), key=lambda c: c["name"])


def expand(cwd: Path, text: str, project: bool = True, taken: Any = (), *,
           invocation: dict[str, Any] | None = None) -> str | None:
    """Expand `/name words`, or return None if unknown. Optionally identify the invocation for display."""
    parts = text.split(maxsplit=1)
    if not parts:
        return None
    if not parts[0].startswith("/"):
        return expand_inline(cwd, text, project, taken)
    name, args = parts[0][1:].lower(), parts[1].strip() if len(parts) == 2 else ""
    commands = available(cwd, project, taken)
    command = next((c for c in commands if c["name"] == name), None)
    if command is None:
        return None
    if command["kind"] == "skill":
        body = _with_skills(args, inline_names(text.strip()), commands, leading=name, invocation=invocation)
    else:
        body = _template(command)
        if body is None:
            return None
        body = _fill(body, args)
    if invocation is not None and body.strip():
        invocation.update(name=name, kind=command["kind"])
    return body.strip()


def _template(command: dict[str, str]) -> str | None:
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
    return body


def builtin(name: str) -> str | None:
    """Only packaged templates may become application instructions, never local overrides."""
    body = _template({"kind": "builtin", "path": str(BUILTIN_DIR / f"{name}.md")})
    return _fill(body, "") if body else None


def _fill(body: str, args: str) -> str:
    if "$ARGUMENTS" in body:
        body = body.replace("$ARGUMENTS", args)
    elif args:
        body = body.rstrip() + "\n\n" + args
    return body.strip()


def _skill_note(command: dict[str, str]) -> str:
    return f"Use the `{command['name']}` skill: read {command['path']} first and follow it."


# Whole tokens only: paths, punctuation and code examples must not start a new argument list.
COMMAND_NAME = r"(?ai:/(?:[\w-]+/)?[a-z0-9][\w-]*|[a-z0-9][\w-]{0,39})"
TOKEN = re.compile(rf"(?<!\S)/({COMMAND_NAME})(?=\s|$)")


def expand_message(cwd: Path, text: str, project: bool, taken: Any, invocation: dict[str, Any] | None) -> str:
    """Expand a web message once, in source order. Never scan inserted templates for more commands."""
    if "/" not in text:
        return text
    source = text.strip()
    # Quoted transcript text is data, including slash commands and unmatched Markdown fences.
    visible = attachments.REFERENCE.sub(lambda m: "x" * len(m[0]), source)
    visible = prose(re.sub(r"<q>[^<]*</q>", lambda m: "x" * len(m[0]), visible))
    tokens = list(TOKEN.finditer(visible))
    if not tokens:
        return text
    commands = {c["name"]: c for c in available(cwd, project, taken)}
    # History and chips key on the token minus its first slash, keeping /x and //x distinct.
    if any(m[1].startswith("/") for m in tokens):
        commands.update(("/" + c["name"].lower(), c) for c in net_skills.commands())
    matches = [(m, commands[m[1].lower()]) for m in tokens if m[1].lower() in commands]
    if not matches:
        return text
    parts = [source[:matches[0][0].start()].rstrip()]
    templates: dict[str, str] = {}
    kinds = {}
    for i, (match, command) in enumerate(matches):
        name, kind = command["name"], command["kind"]
        kinds[match[1].lower()] = kind
        end = matches[i + 1][0].start() if i + 1 < len(matches) else len(source)
        args = source[match.end():end].strip()
        if kind == "skill":
            parts.append((_skill_note(command) + "\n\n" + args).rstrip())
        else:
            if name not in templates:
                template = _template(command)
                if template is None:
                    return text
                templates[name] = template
            parts.append(_fill(templates[name], args))
    expanded = "\n\n".join(filter(None, parts))
    if expanded and invocation is not None:
        # All occurrences resolve against one snapshot. History must not need today's command files.
        if len(matches) == 1 and not matches[0][0].start():
            match, command = matches[0]
            invocation.update(name=match[1].lower(), kind=command["kind"])
        else:
            invocation["kinds"] = kinds
    return expanded or text


INLINE = re.compile(r"(?<!\S)/([a-z0-9][a-z0-9_-]{0,39})(?![\w/.-])", re.I)


def prose(text: str) -> str:
    """Hide code from both completion and expansion, including unfinished examples while typing."""
    if "`" not in text and "~~~" not in text:
        return text
    lines = []
    fence = ticks = ""
    for line in text.split("\n"):
        if fence:
            marker = line.strip()
            if marker.startswith(fence) and not marker.strip(fence[0]):
                fence = ""
            lines.append(" " * len(line))
            continue
        opener = re.match(r"\s*(`{3,}|~{3,})", line)
        if opener:
            fence, ticks = opener[1], ""
            lines.append(" " * len(line))
            continue
        parts = re.split(r"(`+)", line)
        for i, part in enumerate(parts):
            if i % 2:
                ticks = "" if ticks == part else ticks or part
            elif ticks:
                parts[i] = " " * len(part)
        lines.append("".join(parts))
    return "\n".join(lines)


def inline_names(text: str) -> list[str]:
    return list(dict.fromkeys(m[1].lower() for m in INLINE.finditer(prose(text))))


def _with_skills(text: str, names: list[str], commands: list[dict[str, str]], leading: str = "",
                 invocation: dict[str, Any] | None = None) -> str:
    skills = {c["name"]: c for c in commands if c["kind"] == "skill"}

    inline = [n for n in names if n in skills and n != leading]
    if invocation is not None and inline:
        invocation["inline"] = inline
    notes = [_skill_note(skills[n]) for n in inline]
    if leading:
        text = (_skill_note(skills[leading]) + "\n\n" + text).rstrip()
    return text.rstrip() + "\n\n" + "\n".join(notes) if notes else text


def expand_inline(cwd: Path, text: str, project: bool = True, taken: Any = ()) -> str:
    names = inline_names(text) if "/" in text else []
    return _with_skills(text, names, available(cwd, project, taken)) if names else text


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
