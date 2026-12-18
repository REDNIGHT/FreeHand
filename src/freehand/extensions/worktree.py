"""Checkout bridge for interactive controllers, never for the standalone agent or unrelated Bash calls."""
from __future__ import annotations

import contextlib
import json
import shlex
import socket
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Iterator

from freehand import session
from freehand.extensions.checkout_policy import CheckoutAgent
from freehand.extensions.context import session_workspace
from freehand.worktree_cli import SOCKET_ENV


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


class WebAgent(CheckoutAgent):
    """Leave ordinary Bash calls and the standalone runtime alone. Only the controller owns the checkout."""
    worktree_command: Callable[[dict], dict] | None = None

    @contextlib.contextmanager
    def checkout_scope(self, controller, enabled: bool, move: Callable) -> Iterator[None]:
        """Never leave a listener callback bound to the preceding turn or its snapshot."""
        def run(args: dict) -> dict:
            result = controller.workbench.worktree_for_turn(controller, args, move)
            if result is not None:
                return result
            here = session_workspace(controller.cwd, controller.dir)
            self.meta["workspace"] = here
            return here

        self.worktree_command = run if enabled and self.meta.get("workspace", {}).get("vcs") else None
        try:
            yield
        finally:
            self.worktree_command = None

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
                result = self._checked_bash(invocation, k)
            finally:
                finished.set()
                worker.join()
        if completed and result.rpartition('\n')[2].startswith('[exit 0,'):
            self.failed_batch = None
        return result
