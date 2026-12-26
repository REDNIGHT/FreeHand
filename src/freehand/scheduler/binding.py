"""Bind a wake plan to a trusted, existing session and its current worktree."""
from __future__ import annotations

import json
import re
from pathlib import Path

from freehand import session, usercommands
from freehand.runtime import auth

from . import probe
from .storage import require


def check_instructions(cwd):
    # Context and slash-command discovery read the files themselves. Reject redirection before either lookup.
    roots = session.skill_dirs(cwd)
    files = [*session.project_files(cwd), *(root for root in roots if root.exists())]
    for root in roots:
        if root.is_dir():
            files.extend(root.glob('*/SKILL.md'))
    for root in usercommands.command_dirs(cwd):
        if root.is_dir():
            files.extend(root.glob('*.md'))
    for path in files:
        require(path.resolve() == path.absolute(), '项目指令、命令和 Skill 不能通过符号链接加载')
        if path not in roots:
            require(path.is_file() and path.stat().st_nlink == 1, '指令和 Skill 必须是独立的普通文件')


def directory(sid):
    require(isinstance(sid, str) and re.fullmatch('[a-zA-Z0-9_-]+', sid), '会话编号无效')
    d = session.sessions_dir() / sid
    require(d.resolve() == d and d.is_dir() and not (d / session.TRASHED_AT).exists(), '会话不存在')
    return d


def binding(sid):
    d = directory(sid)
    info = session.info(d)
    require(info.get('id') == sid and info.get('interactive') and not info.get('archived') and info.get('cwd')
            and session.project_path(info), '请打开一个未归档的项目对话')
    project = Path(session.project_path(info))
    root = Path(info['cwd'])
    home = auth.home().resolve()
    require(project.resolve() == project and root.resolve() == root and project.is_dir() and root.is_dir()
            and not home.is_relative_to(root) and not project.is_relative_to(home), '项目目录无效')
    if root != project:
        require(info.get('worktree') and (not root.is_relative_to(home) or root.is_relative_to(home / 'worktrees')),
                '无效的工作树')
    require(session.trust(project) is True, '请先在会话中明确设置信任此项目')
    config = json.loads((d / 'config.json').read_text(encoding='utf-8'))
    require(not config.get('input_locked'), '当前对话已禁止输入，定时任务已禁用。')
    require(config.get('workdir') == str(root) and config.get('project_instructions') is not False, '会话工作目录或信任已变更')
    stat = root.stat()
    return {'session': sid, 'project': str(root), 'owner': str(project), 'identity': [stat.st_dev, stat.st_ino]}


def check_project(spec):
    current = binding(spec['session'])
    require(all(spec.get(k) == v for k, v in current.items()), '项目或工作树已变更，请重新确认')
    return Path(current['project'])


def validate(sid, data):
    require(data.get('confirm') is True, '请确认启用无人值守执行')
    require(data.get('sandbox') is True, '请确认启用隔离 Bash')
    spec = dict(binding(sid), sandbox=True)
    kind = data.get('kind')
    require(kind in ('once', 'delay', 'event'), '触发方式无效')
    prompt = data.get('prompt')
    require(isinstance(prompt, str) and 0 < len(prompt.strip()) <= 12000, '请填写唤醒消息')
    spec.update(kind=kind, prompt=prompt.strip(), skip=data.get('skip', True), auto=data.get('auto', False),
                access=data.get('access', 'read'))
    require(spec['access'] in ('read', 'write') and type(spec['auto']) is bool and type(spec['skip']) is bool,
            '计划选项无效')
    agreement = data.get('agreement', '')
    require(isinstance(agreement, str) and len(agreement) <= 4000, '续行约定过长')
    spec['agreement'] = agreement.strip() if spec['auto'] else ''
    if kind == 'once':
        at = data.get('at')
        require(type(at) is int and 0 < at < 253402300800, '请选择指定时间')
        spec['at'] = at
    else:
        seconds = data.get('interval')
        require(type(seconds) is int and 60 <= seconds <= 366 * 86400, '间隔应在 60 秒到 366 天之间')
        spec['interval'] = seconds
    if kind == 'event':
        spec['digest'] = probe.digest(data.get('source'))
    check_instructions(Path(spec['project']))
    return spec
