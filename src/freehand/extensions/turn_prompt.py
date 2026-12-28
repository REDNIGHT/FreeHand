"""Compose application instructions once per controller turn, in a stable order."""
from freehand.extensions import auto_merge, bot_context


def suffix(c, *, command: dict) -> str:
    manual = (command.get('name') == 'merge' and command.get('kind') == 'builtin'
              or command.get('kinds', {}).get('merge') == 'builtin')
    return auto_merge.prompt_suffix(c, manual=manual) + bot_context.prompt_suffix(c)
