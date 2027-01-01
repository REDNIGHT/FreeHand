"""Pinned managers can edit Markdown in this checkout's configured task source folders."""
import os
from pathlib import Path
import tempfile

from freehand import conflicts, conversation_branch, hgflow, project_rules, safepath, task_panel, workflow_checkout
from freehand.runtime import osutil
from freehand.workbench import WorkbenchError, require


STALE = 'Document changed. Read it again before saving. 文档已变化，未覆盖。'
RULE_NAMES = {Path(name).name.casefold() for name in project_rules.FIXED} | {'skill.md'}


def document(root: Path, directories: list[str], name: str) -> Path:
    require(isinstance(name, str) and name and not any(c in name for c in '\\:\0\r\n'), 'Invalid document path.')
    relative = Path(name)
    require(not relative.anchor and relative.suffix.lower() == '.md', 'Use a worktree-relative .md file.')
    require(relative.name.casefold() not in RULE_NAMES and not project_rules.valid(relative.as_posix().casefold())
            and all(part.casefold() != '.tasks' for part in relative.parts),
            'Task data and instruction files are not editable.')
    require(any(p.parts and p.as_posix() in directories for p in relative.parents),
            'Choose a configured task source folder. 请先在项目中配置任务资料目录。', 403)
    # The task panel already rejects traversal, linked directories and VCS metadata.
    task_panel.source_directory(root, relative.parent.as_posix())
    for parent in relative.parents:
        if parent.parts:
            require(not any((root / parent / vcs).exists() for vcs in ('.git', '.hg')), 'Nested checkout.', 409)
    path = root / relative
    require(not osutil.is_link(path) and (not path.exists() or path.is_file()), 'Choose a regular Markdown file.')
    return path


def save(root: Path, path: Path, old: str | None, text: str) -> dict:
    require(isinstance(text, str) and text and '\0' not in text, 'Supply Markdown on stdin.')
    if old and '\r\n' in old:
        text = text.replace('\r\n', '\n').replace('\n', '\r\n')
    raw = text.encode('utf-8')
    if old is None:
        # Like task creation, publish a complete file without replacing a concurrent creation.
        safepath.make_parents(root, path)
        tmp = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
        try:
            with tmp:
                tmp.write(raw)
            os.link(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)
    else:
        project_rules.write_file(path, raw, existing=True)
    return {'version': task_panel.digest(text)}


def operate(parent, project: str, flow: dict, data: dict) -> dict:
    root = parent.cwd
    workflow_checkout.check_target(Path(project), root, flow['vcs'])
    conversation_branch.check_send(parent, flow=flow)
    if 'write' in data:
        unresolved = hgflow.unresolved(root) if flow['vcs'] == 'hg' else conflicts.unresolved(root)
        require(not unresolved, 'Resolve merge conflicts before editing task documents.', 409)
    try:
        with task_panel.locked():
            folders = task_panel.location(root, task_panel.project_settings(project))['directories']
            if 'document' not in data:
                require('write' not in data, 'Supply a document path.')
                return {'directories': folders}
            path = document(root, folders, data['document'])
            old = path.read_bytes().decode('utf-8') if path.exists() else None
            version = 'new' if old is None else task_panel.digest(old)
            if 'write' not in data:
                return {'text': old, 'version': version}
            require(data['write'] == version, STALE, 409)
            return save(root, path, old, data.get('text'))
    except FileExistsError:
        raise WorkbenchError(STALE, 409) from None
    except OSError as exc:
        raise WorkbenchError(str(exc), 409) from exc
