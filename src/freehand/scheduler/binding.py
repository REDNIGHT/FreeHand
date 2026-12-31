"""Bind a wake plan to a trusted, existing session and its current worktree."""
from __future__ import annotations

import json
from pathlib import Path

from freehand import session, workflow
from freehand.runtime import auth

from .storage import check_sid, require

AGREEMENT_ZH = """请在最终回复末尾给出一个调度决定，附简短原因。格式示例：
<schedule>{"action":"wake","after_minutes":30,"reason":"稍后复查"}</schedule>
wake：after_minutes 至少 1 分钟，或用 at 指定带时区的 ISO 时间，最远 366 天。也可用 complete（结束）、pause（等我决定），这些决定只包含 action 和 reason。"""
AGREEMENT_EN = (
    'At the end, give one scheduling decision with a short reason. Example:\n'
    '<schedule>{"action":"wake","after_minutes":30,"reason":"Check again"}</schedule>\n'
    'wake: after_minutes ≥ 1 or at (ISO with timezone), up to 366 days. '
    'Otherwise use complete (done), pause (ask me) with only action and reason.'
)


def directory(sid):
    check_sid(sid)
    # Resolve the configured home, not a redirected sessions directory or session.
    d = auth.home().resolve() / 'sessions' / sid
    require(d.resolve() == d and d.is_dir() and not (d / session.TRASHED_AT).exists(), '会话不存在')
    return d


def binding(d):
    sid = d.name
    info = session.info(d)
    project_path = session.project_path(info)
    require(info.get('id') == sid and info.get('interactive') and not info.get('archived') and info.get('cwd')
            and project_path, '请打开一个未归档的项目对话')
    require(not workflow.is_unpinned_task(d, info), '工作流内仅置顶对话可使用定时任务。')
    project = Path(project_path)
    root = Path(info['cwd'])
    home = auth.home().resolve()
    require(project.resolve() == project and root.resolve() == root and project.is_dir() and root.is_dir()
            and not home.is_relative_to(root) and not project.is_relative_to(home), '项目目录无效')
    if root != project:
        require(info.get('worktree') and (not root.is_relative_to(home) or root.is_relative_to(home / 'worktrees')),
                '无效的工作树')
    require(session.trust(project) is True, '请先在会话中明确设置信任此项目')
    config = json.loads((d / 'config.json').read_text(encoding='utf-8'))
    require(not config.get('input_locked'), '当前对话已禁止发送，定时任务已禁用。')
    require(config.get('workdir') == str(root) and config.get('project_instructions') is not False, '会话工作目录或信任已变更')
    stat = root.stat()
    return {'session': sid, 'project': str(root), 'owner': str(project), 'identity': [stat.st_dev, stat.st_ino]}


def check_project(spec, folder):
    current = binding(folder)
    require(all(spec.get(k) == v for k, v in current.items()), '项目或工作树已变更，请重新确认')
    return Path(current['project'])


def validate(folder, data):
    require(data.get('confirm') == 'conversation', '请确认按当前对话权限自动发送消息')
    spec = dict(binding(folder), execution='conversation')
    kind = data.get('kind')
    require(kind in ('once', 'delay'), '触发方式无效')
    prompt = data.get('prompt')
    require(isinstance(prompt, str) and 0 < len(prompt.strip()) <= 12000, '请填写唤醒消息')
    spec.update(kind=kind, prompt=prompt.strip(), skip=data.get('skip', True), auto=data.get('auto', False))
    require(type(spec['auto']) is bool and type(spec['skip']) is bool, '计划选项无效')
    agreement = AGREEMENT_ZH if data.get('language') == 'zh' else AGREEMENT_EN
    spec['agreement'] = agreement if spec['auto'] else ''
    if kind == 'once':
        at = data.get('at')
        require(type(at) is int and 0 < at < 253402300800, '请选择指定时间')
        spec['at'] = at
    else:
        seconds = data.get('interval')
        require(type(seconds) is int and 60 <= seconds <= 366 * 86400, '间隔应在 60 秒到 366 天之间')
        spec['interval'] = seconds
    return spec
