"""Project rule files for the project panel, independent of session instruction loading."""
from __future__ import annotations

import os
import stat
import tempfile
from pathlib import Path

from freehand import safepath
from freehand.runtime import osutil
from freehand.workbench import require


TARGET = 'AGENTS.md'
FIXED = (TARGET, 'CLAUDE.md', 'GEMINI.md', 'AGENTS.override.md', '.claude/CLAUDE.md', 'CLAUDE.local.md',
         '.github/copilot-instructions.md')
GROUPS = {'.claude/rules': '.md', '.cursor/rules': '.mdc', '.github/instructions': '.instructions.md'}


def valid(name: str) -> bool:
    if name in FIXED:
        return True
    parent, _, leaf = name.rpartition('/')
    suffix = GROUPS.get(parent)
    if not suffix or not leaf.endswith(suffix) or len(leaf) <= len(suffix):
        return False
    return not any(c in leaf for c in '\\:\r\n\0')


def catalog(root: Path) -> dict:
    # Keep the picker available when only the initial preview fails.
    rules = {}
    try:
        files = _rule_files(root)
        rules['files'] = files
        rules['templates'] = [*FIXED, *(f'{parent}/*{suffix}' for parent, suffix in GROUPS.items())]
        if files:
            rules['text'] = read(root, files[0])
    except (ValueError, OSError) as exc:
        rules['error'] = str(exc)
    return rules


def _rule_files(root: Path) -> list[str]:
    files = []
    for name in FIXED:
        try:
            safepath.check_within(root, root / name).lstat()
        except (FileNotFoundError, safepath.OutsideRoot):
            continue
        files.append(name)
    for parent, suffix in GROUPS.items():
        try:
            pattern = safepath.check_within(root, root / parent / ('*' + suffix))
        except safepath.OutsideRoot:
            continue
        for path in sorted(pattern.parent.glob(pattern.name)):
            name = f'{parent}/{path.name}'
            if valid(name) and not path.is_dir():
                files.append(name)
    return files


def read(root: Path, name: str) -> str | None:
    require(isinstance(name, str) and valid(name), 'Unknown project rule file.')
    path = safepath.check_within(root, root / name)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return None
    require(stat.S_ISREG(info.st_mode), f'{name} is not a regular file.')
    require(info.st_size <= 1_000_000, f'{name} is larger than 1 MB.')
    return path.read_bytes().decode('utf-8')


def save(root: Path, data: dict) -> str:
    name, text = data.get('name'), data.get('text')
    require(isinstance(text, str) and 'previous' in data, 'Missing project rule content.')
    old = read(root, name)
    require(old == data['previous'], f'{name} changed. Refresh the project before saving.', 409)
    if 'source' in data:
        require(name == TARGET and data['source'] != TARGET, 'Import into AGENTS.md only.')
        require(read(root, data['source']) == text, 'Source changed. Refresh the project before importing.', 409)
    elif old and '\r\n' in old:
        text = text.replace('\r\n', '\n').replace('\n', '\r\n')
    raw = text.encode('utf-8')
    require(len(raw) <= 1_000_000, f'{name} is larger than 1 MB.')
    path = root / name
    safepath.make_parents(root, path)
    write_file(path, raw, existing=old is not None)
    return text


def write_file(path: Path, raw: bytes, *, existing: bool) -> None:
    tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            tmp.write(raw)
        if existing:
            os.chmod(tmp.name, stat.S_IMODE(path.stat().st_mode) & 0o777)
        osutil.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
