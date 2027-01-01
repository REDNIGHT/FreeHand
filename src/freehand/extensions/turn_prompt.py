"""Compose application instructions once per controller turn, in a stable order."""
from freehand import session
from freehand.extensions import auto_commit, auto_merge, bot_context, flow_handoff, flow_memory, project_memory
from freehand.extensions import read_only


def _flow_hint(c, pinned) -> str:
    if not c.workflow_stage:
        return ''
    command = session.own_command()
    if pinned:
        return (f'\n\n当前对话是工作流的置顶管理对话，可通过 `{command} flow --help` 查询流信息和管理本流任务。'
                f'工作树只读，唯一例外是按用户明确要求通过 `{command} flow doc --help` 所述命令，'
                '在本流工作树已配置的任务资料目录中创建或修改普通 .md 文档。流运行时也立即写入。'
                '不得修改项目规则、任务数据文件或版本库状态，不得通过其他命令或脚本写入。')
    return f'\n\n当前对话属于工作流，可通过 `{command} flow --help` 查询相关流和对话信息。'


def compose(c, *, command: dict) -> str:
    manual = (command.get('name') == 'merge' and command.get('kind') == 'builtin'
              or command.get('kinds', {}).get('merge') == 'builtin')
    info = session._header(c.dir)
    # An ordinary conversation can have a tree parent too.
    flow_id = info.get('tree_parent') if c.workflow_stage else None
    pinned = c.workflow_stage == 'prep' and bool(info.get('flow_pinned_at'))
    # Pinning changes between turns without reloading the underlying read-only agent.
    base = c.agent.prompt.removesuffix(read_only.PROMPT) if pinned else c.agent.prompt
    explicit_commit_or_merge = (command.get('name') in ('commit', 'merge')
                                or any(name in command.get('kinds', {}) for name in ('commit', 'merge')))
    commit = '' if explicit_commit_or_merge else auto_commit.prompt_suffix(c)
    return (base + commit + auto_merge.prompt_suffix(c, manual=manual)
            + project_memory.prompt_suffix(c, info=info) + flow_memory.prompt_suffix(c, flow_id)
            + bot_context.prompt_suffix(c) + _flow_hint(c, pinned)
            + flow_handoff.prompt_suffix(c.flow_handoff))
