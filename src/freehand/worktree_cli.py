"""A one-command bridge from the model's Bash process to its live web conversation."""
from __future__ import annotations

import argparse
import json
import os
import socket
import sys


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
