"""Manage discovered project skills without changing session skill discovery."""
from __future__ import annotations

import io
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys

from freehand import hgshares, project_rules, safepath, session, workbench
from freehand.workbench import WorkbenchError, require


_CHANGED = 'Skill changed. Refresh project skills. 技能已变化，请刷新项目技能。'
_FIELD = 'disable-model-invocation'


def _version(path: Path) -> str:
    info = path.lstat()
    return f'{path.parent.stat().st_ino}:{info.st_ino}:{info.st_mtime_ns}:{info.st_size}'


def _skills(cwd: Path, root: Path) -> dict:
    # Filter after the official name resolution so a shadowed skill never becomes a deletion target.
    found = {}
    for skill in session.skills(cwd):
        if skill['source'] != 'project':
            continue
        path = Path(skill['path'])
        try:
            safepath.check_within(root, path)
            if stat.S_ISREG(path.lstat().st_mode):
                found[skill['name']] = {**skill, 'version': _version(path)}
        except (FileNotFoundError, safepath.OutsideRoot):
            continue
    return found


def catalog(cwd: Path) -> dict:
    key = session.project_key(cwd)
    if session.trust(cwd, key) is not True:
        return {'trusted': False, 'items': []}
    return {'trusted': True, 'items': list(_skills(cwd, Path(key)).values())}


def _invocation(raw: bytes, enabled: bool) -> bytes:
    # Preserve BOM, line endings and the original body, including code blocks and horizontal rules.
    bom = b'\xef\xbb\xbf' if raw.startswith(b'\xef\xbb\xbf') else b''
    text = raw[len(bom):].decode('utf-8')
    lines = text.splitlines(keepends=True)
    nl = '\r\n' if '\r\n' in text else '\n'
    field = f'{_FIELD}: true{nl}'
    if lines and lines[0].strip() == '---':
        end = next((i for i in range(1, len(lines)) if lines[i].rstrip() == '---'), None)
        require(end is not None, 'Incomplete SKILL.md header. 技能文件头不完整。', 409)
        header = [line for line in lines[1:end] if line.partition(':')[0].rstrip() != _FIELD]
        if not enabled:
            header.append(field)
        lines[1:end] = header
    elif not enabled:
        lines.insert(0, f'---{nl}{field}---{nl}')
    result = bom + ''.join(lines).encode('utf-8')
    meta, complete = session._parse_header(session._skill_lines(io.BytesIO(result)))
    require(complete and session._model_invocation(meta.get(_FIELD)) == enabled,
            'Cannot update this SKILL.md header. 无法更新技能文件头。', 409)
    return result


def copy_folder(folder: Path) -> None:
    # Native file references let the file manager paste the whole directory, not a path string.
    payload = env = None
    if sys.platform == 'darwin':
        script = """ObjC.import('AppKit');
function run(argv) {
    const board = $.NSPasteboard.generalPasteboard;
    const url = $.NSURL.fileURLWithPath(argv[0]);
    board.clearContents;
    if (!board.writeObjects($.NSArray.arrayWithObject(url))) throw Error('Copy failed');
}"""
        args = ['/usr/bin/osascript', '-l', 'JavaScript', '-e', script, str(folder)]
    elif sys.platform == 'win32':
        script = ('Add-Type -AssemblyName System.Windows.Forms; '
                  '$files = New-Object System.Collections.Specialized.StringCollection; '
                  '[void]$files.Add($env:FREEHAND_SKILL_FOLDER); '
                  '[Windows.Forms.Clipboard]::SetFileDropList($files)')
        args = ['powershell.exe', '-NoProfile', '-STA', '-Command', script]
        env = {**os.environ, 'FREEHAND_SKILL_FOLDER': str(folder)}
    else:
        args = (['wl-copy', '--type', 'text/uri-list'] if os.getenv('WAYLAND_DISPLAY') and shutil.which('wl-copy')
                else ['xclip', '-selection', 'clipboard', '-t', 'text/uri-list'])
        payload = (folder.as_uri() + '\r\n').encode()
    subprocess.run(args, input=payload, env=env,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=10)


def operate(cwd: Path, data: dict) -> dict:
    key = session.project_key(cwd)
    require(session.trust(cwd, key) is True, 'Trust this project first. 请先信任该项目。', 409)
    require(isinstance(data.get('name'), str), 'Choose a project skill.')
    skill = _skills(cwd, Path(key)).get(data['name'])
    require(skill and skill['path'] == data.get('path') and skill['version'] == data.get('version'), _CHANGED, 409)
    path = Path(skill['path'])
    action = data.get('action')
    if action == 'open':
        workbench.open_folder(path.parent)
    elif action == 'copy':
        try:
            copy_folder(path.parent)
        except (OSError, subprocess.SubprocessError):
            raise WorkbenchError('Cannot copy the skill folder. 无法复制技能文件夹。', 409) from None
    elif action == 'delete':
        require(data.get('confirm') is True, 'Confirm moving the skill folder to the system Trash.')
        try:
            hgshares._system_trash(path.parent)
        except (OSError, subprocess.SubprocessError):
            raise WorkbenchError('Cannot move skill to Trash. 无法将技能移到系统废纸篓。', 409) from None
    elif action == 'invocation':
        enabled = data.get('enabled')
        require(isinstance(enabled, bool), 'Choose whether to allow model invocation.')
        if not enabled:
            workbench.require_skill_name(skill['name'])
        raw = _invocation(path.read_bytes(), enabled)
        require(_version(path) == skill['version'], _CHANGED, 409)
        project_rules.write_file(path, raw, existing=True)
        return {'version': _version(path)}
    else:
        raise WorkbenchError('Unknown project skill operation.')
    return {'ok': True}
