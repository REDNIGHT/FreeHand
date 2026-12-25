"""Compose application instructions once per controller turn, in a stable order."""
from freehand.extensions import auto_merge, bot_context


def suffix(c, *, first: bool) -> str:
    return auto_merge.prompt_suffix(c, first=first) + bot_context.prompt_suffix(c)
