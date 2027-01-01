"""Catch common accidental writes in AI commands. This is not a shell sandbox."""
from __future__ import annotations

import re
import shlex
from pathlib import Path

from freehand.runtime import osutil

PROMPT = ("\n\n当前对话处于只读模式。仅允许阅读、搜索、分析和讨论，禁止创建、修改、删除、移动任何文件，"
          "禁止执行会改变文件系统或版本库状态的命令，也不要通过脚本或其他工具间接写入。"
          "如需修改，请告知用户关闭只读模式。")
BLOCKED = "只读模式已开启，命令未执行。请使用只读方式继续分析。"

_WRITES = set("rm rmdir unlink mv cp install touch mkdir ln chmod chown chgrp tee truncate dd patch apply_patch "
              "rsync git-apply git-commit git-push".split())
_GIT_READS = set("status diff diff-tree diff-index log show blame grep ls-files ls-tree rev-parse rev-list "
                 "describe cat-file merge-base shortlog show-ref name-rev for-each-ref check-ignore "
                 "version help".split())


def _writes(words: list[str]) -> bool:
    prefixes = ('!', 'if', 'then', 'else', 'do', '{', 'command', 'sudo', 'env', 'nohup', 'time')
    for i, word in enumerate(words):
        if word not in prefixes and not re.match(r'\w+=', word) and not word.startswith('-'):
            name, args = Path(word).name, words[i + 1:]
            break
    else:
        return False
    if osutil.WINDOWS:
        name = name.lower().removesuffix('.exe')
    if name in _WRITES:
        return True
    if name in ('bash', 'sh', 'zsh') and len(args) >= 2 and args[0] in ('-c', '-lc'):
        return blocked(args[1])
    if name == 'xargs':
        return _writes([a for a in args if not a.isdigit()])
    if name.startswith('python') and args[:2] == ['-m', 'freehand']:
        name, args = 'freehand', args[2:]
    if name == 'freehand':
        return args[:2] == ['worktree', 'start']
    if name == 'hg':
        return any(a in ('add', 'remove', 'commit', 'revert', 'update', 'merge', 'push', 'pull') for a in args)
    if name in ('sed', 'gsed', 'perl'):
        return any(a.startswith(('-i', '--in-place')) or a in ('-pi', '-ni', '-Ei', '-ri') for a in args)
    if name == 'find':
        return any(a in ('-delete', '-exec', '-execdir', '-fprint', '-fprint0') for a in args)
    if name == 'git':
        while args and args[0].startswith('-'):
            args = args[2:] if args[0] in ('-C', '-c', '--git-dir', '--work-tree') else args[1:]
        if not args:
            return False
        if any(a == '--output' or a.startswith('--output=') for a in args):
            return True
        if args[0] in ('branch', 'tag'):
            return len(args) > 1 and not all(a in ('-a', '-r', '-v', '-vv', '--list', '--show-current')
                                              for a in args[1:])
        if args[0] in ('worktree', 'stash', 'remote'):
            return len(args) < 2 or args[1] not in ('list', 'show', '-v', 'get-url')
        return args[0] not in _GIT_READS
    if name in ('python', 'python3') and args[:2] == ['-m', 'pip']:
        name, args = 'pip', args[2:]
    if name in ('pip', 'pip3', 'npm', 'pnpm', 'yarn', 'uv', 'brew'):
        return any(a in ('install', 'i', 'ci', 'add', 'remove', 'uninstall', 'update', 'upgrade', 'sync', 'build')
                   for a in args)
    return False


def blocked(command: str) -> bool:
    # Keep newlines as command separators, and quoted arguments such as grep 'rm' intact.
    lexer = shlex.shlex(command, punctuation_chars=';&|()<>\n')
    lexer.whitespace = ' \t\r'
    lexer.whitespace_split = True
    lexer.commenters = ''  # shlex otherwise consumes the next command's separator with a comment.
    try:
        tokens = list(lexer)
    except ValueError:
        return True
    words = []
    for i, token in enumerate(tokens):
        target = tokens[i + 1] if i + 1 < len(tokens) else ''
        if (token == '>&' and target.isdigit()) or (token == '>' and target == '/dev/null'):
            continue
        if token and all(c in ';&|()<>\n' for c in token):
            if '>' in token or _writes(words):
                return True
            words = []
        else:
            words.append(token.strip("'\""))
    return _writes(words)
