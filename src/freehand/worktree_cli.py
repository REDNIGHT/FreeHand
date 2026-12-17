"""A one-command bridge from the model's Bash process to its live web conversation."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import shlex
import socket
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable

from freehand import session
from freehand.runtime.agent import Agent


SOCKET_ENV = 'FREEHAND_WORKTREE_SOCKET'


def register(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser('worktree', help='move the active web or desktop conversation to another checkout',
                       description='Run as a standalone Bash command in a web or desktop project conversation.')
    p.set_defaults(func=command)
    actions = p.add_subparsers(dest='operation', required=True)
    actions.add_parser('current', help='show the active conversation checkout')
    actions.add_parser('list', help='list known worktrees of this repository')
    create = actions.add_parser('create', help='create a Git worktree or Mercurial Share')
    create.add_argument('--switch', action='store_true', help='also move this conversation to the new checkout')
    create.add_argument('target', metavar='NAME', help='new Git branch or independent Hg bookmark')
    create.add_argument('--base', help='starting revision (default: current)', default='')
    switch = actions.add_parser('switch', help='enter another checkout of the same repository')
    switch.add_argument('target', metavar='PATH_OR_NAME', help='checkout path, branch or Hg bookmark')


def command(args: argparse.Namespace) -> int:
    try:
        path = os.environ[SOCKET_ENV]
        request = {'mode': args.operation, 'target': getattr(args, 'target', ''),
                   'base': getattr(args, 'base', ''), 'switch': getattr(args, 'switch', False)}
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.connect(path)
            client.sendall(json.dumps(request).encode() + b'\n')
            with client.makefile('rb') as reply:
                result = json.loads(reply.readline(4 * 1024 * 1024))
    except (KeyError, ValueError, TypeError, OSError):
        print('Run this command on its own in an active Freehand web or desktop project conversation.', file=sys.stderr)
        return 1
    if 'error' in result:
        print(result['error'], file=sys.stderr)
        return 1
    print(json.dumps(result['workspace'], ensure_ascii=False))
    return 0


def _checkout_command(command: str) -> bool:
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    for prefix in (['freehand'], shlex.split(session.own_command())):
        if words[:len(prefix) + 1] == [*prefix, 'worktree']:
            return len(words) > len(prefix) + 1 and words[len(prefix) + 1] in ('switch', 'create', 'current', 'list')
    return False


def _compound(command: str) -> bool:
    # The running shell stays in its original cwd, even after a successful switch.
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    return ('\n' in command.strip() or '`' in command or '$(' in command
            or any(token and not token.strip(lexer.punctuation_chars) for token in lexer))


class WebAgent(Agent):
    """Leave ordinary Bash calls and the standalone runtime alone. Only the controller owns the checkout."""
    worktree_command: Callable[[dict], dict] | None = None
    failed_batch: int | None = None

    def tool_bash(self, args: dict[str, Any], k: int) -> str:
        turn = self.meta['turn']
        if self.failed_batch == turn:
            return 'Not run: the preceding worktree switch failed. Check the current folder before retrying.'
        cmd = str(args.get('command') or '')
        if not self.worktree_command or 'worktree' not in cmd or not _checkout_command(cmd):
            return super().tool_bash(args, k)
        # Fail closed even if the CLI cannot start, the command times out or a user hook blocks it.
        self.failed_batch = turn
        if _compound(cmd):
            return 'Not run: use a standalone worktree command, then run commands in the new directory separately.'
        move = self.worktree_command
        finished = threading.Event()
        completed = False

        def serve() -> None:
            nonlocal completed
            while not finished.is_set():
                try:
                    conn, _ = listener.accept()
                except socket.timeout:
                    continue
                with conn:
                    conn.settimeout(3)
                    try:
                        with conn.makefile('rb') as stream:
                            request = json.loads(stream.readline(65536))
                        if finished.is_set():
                            return
                        response = {'workspace': move(request)}
                        completed = True
                    except Exception as exc:
                        response = {'error': str(exc)}
                    # The person may have stopped the shell while the controller saved the checkout.
                    with contextlib.suppress(OSError):
                        conn.sendall(json.dumps(response).encode() + b'\n')
                return

        # macOS limits Unix socket paths to 103 bytes; the session directory alone can be longer.
        with (tempfile.TemporaryDirectory(dir='/tmp') as tmp,
              socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener):
            path = str(Path(tmp) / 'worktree.sock')
            listener.bind(path)
            listener.listen(1)
            listener.settimeout(.1)
            # Never publish a listener in session state or in the server's process-wide environment.
            invocation = {**args, 'command': f'{SOCKET_ENV}={shlex.quote(path)} {cmd}'}
            worker = threading.Thread(target=serve, name='freehand-worktree')
            worker.start()
            try:
                result = super().tool_bash(invocation, k)
            finally:
                finished.set()
                worker.join()
        if completed and result.rpartition('\n')[2].startswith('[exit 0,'):
            self.failed_batch = None
        return result
