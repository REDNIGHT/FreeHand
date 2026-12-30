"""Compose application instructions once per controller turn, in a stable order."""
from freehand import session
from freehand.extensions import auto_commit, auto_merge, bot_context, flow_handoff, flow_memory, project_memory


def _flow_hint(c, info) -> str:
    if not c.waterfall_stage:
        return ''
    command = session.own_command()
    if c.waterfall_stage == 'prep' and info.get('flow_pinned_at'):
        return f'\n\n当前对话是瀑布流的置顶管理对话，可通过 `{command} flow --help` 查询流信息和管理本流任务。'
    return f'\n\n当前对话属于瀑布流，可通过 `{command} flow --help` 查询相关流和对话信息。'


def suffix(c, *, command: dict) -> str:
    manual = (command.get('name') == 'merge' and command.get('kind') == 'builtin'
              or command.get('kinds', {}).get('merge') == 'builtin')
    info = session._header(c.dir)
    # An ordinary conversation can have a tree parent too.
    flow_id = info.get('tree_parent') if c.waterfall_stage else None
    explicit_commit_or_merge = (command.get('name') in ('commit', 'merge')
                                or any(name in command.get('kinds', {}) for name in ('commit', 'merge')))
    commit = '' if explicit_commit_or_merge else auto_commit.prompt_suffix(c)
    return (commit + auto_merge.prompt_suffix(c, manual=manual) + project_memory.prompt_suffix(c, info=info)
            + flow_memory.prompt_suffix(c, flow_id) + bot_context.prompt_suffix(c) + _flow_hint(c, info)
            + flow_handoff.prompt_suffix(c.flow_handoff))
