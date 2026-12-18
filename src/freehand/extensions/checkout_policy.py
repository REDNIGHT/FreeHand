"""Guard recognizable direct commands. Not a shell interpreter or a sandbox for arbitrary scripts."""
from __future__ import annotations

import contextlib
import re
import shlex
from pathlib import Path

from freehand import checkout_lock as pins
from freehand.runtime.agent import Agent
from freehand.vcs import hg_root
from freehand.workbench import WorkbenchError, require


def _segments(command: str):
    lex = shlex.shlex(command.replace('\\\n', ''), posix=True, punctuation_chars=';&|()\n')
    lex.whitespace = ' \t\r'
    lex.whitespace_split = True
    lex.commenters = ''
    words = []
    try:
        for token in lex:
            if token and not token.strip(lex.punctuation_chars):
                if words:
                    yield words
                    words = []
            else:
                words.append(token)
    except ValueError:
        pass  # Bash will report malformed quoting. Still check the words parsed so far.
    if words:
        yield words


def _commands(command: str, cwd: Path, folder: Path):
    """Track literal cd, Git -C and Hg -R/--cwd, including compound command lines."""
    stack = []
    for words in _segments(command):
        while words and (words[0] in ('!', 'if', 'then', 'else', 'do', '{', 'command', 'exec', 'time', 'env', 'sudo')
                         or re.match(r'^[A-Za-z_]\w*=', words[0])):
            words.pop(0)
        if not words:
            continue
        exe = Path(words.pop(0)).name
        if exe in ('cd', 'pushd') and words:
            stack.append(cwd)
            cwd = cwd / Path(words[-1]).expanduser()
        if exe == 'popd' and stack:
            cwd = stack.pop()
        if exe in ('rm', 'rmdir', 'mv'):
            for word in words:
                if word.startswith('-'):
                    continue
                word = re.sub(r'^\$(?:FREEHAND_SESSION|\{FREEHAND_SESSION\})(?=/|$)', lambda _: str(folder), word)
                path = (cwd / Path(word).expanduser()).resolve()
                if path.name == pins.FILE or (path / pins.FILE).is_file():
                    yield exe, path, 'record', []
                elif path.name in ('.git', '.hg'):
                    yield exe, path.parent, 'tree', []
                elif (path / '.git').exists() or (path / '.hg').is_dir():
                    yield exe, path, 'tree', []
        if exe not in ('git', 'hg'):
            continue
        path = cwd
        while words and words[0].startswith('-'):
            flag = words.pop(0)
            if flag in ('-C', '--cwd', '-R', '--repository', '--work-tree') and words:
                path = path / Path(words.pop(0)).expanduser()
            elif flag.startswith(('--cwd=', '--repository=', '--work-tree=')):
                path = path / Path(flag.split('=', 1)[1]).expanduser()
            elif flag.startswith(('-C', '-R')) and len(flag) > 2:
                path = path / Path(flag[2:]).expanduser()
            elif flag in ('-c', '--config', '--git-dir', '--namespace', '--encoding') and words:
                words.pop(0)
        if words:
            yield exe, path, words[0], words[1:]


def _changes(exe: str, path: Path, action: str, args: list[str]):
    """Yield the affected checkout, or a specific branch whose rename may affect a sibling checkout."""
    names = [s for s in args if not s.startswith('-')]
    if exe in ('rm', 'rmdir', 'mv'):
        yield path, (action, '')
    elif exe == 'git':
        if action == 'branch':
            if any(s in ('--move', '--delete') or re.fullmatch('-[a-zA-Z]*[mMdD][a-zA-Z]*', s) for s in args):
                deleting = any(s in ('-d', '-D', '--delete') for s in args)
                if deleting or len(names) >= 2:
                    for name in names:
                        yield path, name
                else:
                    yield path, None
        elif action == 'worktree' and args and args[0] in ('remove', 'move'):
            if len(names) > 1:
                yield path / Path(names[1]).expanduser(), ('tree', '')
                # Git also accepts an unambiguous trailing path component instead of the full path.
                yield path, ('worktree', names[1])
        elif (action == 'checkout' and '--' in args and args[-1] != '--'
              and not any(a.startswith(('-b', '-B', '--detach', '--orphan')) for a in args)):
            return  # restoring paths only
        elif action == 'bisect' and args and args[0] in ('log', 'terms', 'view', 'visualize', 'help'):
            return  # Inspecting an existing bisect does not check out another revision.
        elif (action in ('switch', 'checkout', 'rebase', 'bisect')
              or action == 'stash' and args[:1] == ['branch']
              or action == 'symbolic-ref' and ('--delete' in args or '-d' in args or len(names) > 1)
              or action == 'update-ref' and 'HEAD' in names
              or action == 'pull' and any(a.startswith('--rebase') for a in args)):
            yield path, None
    elif action == 'unshare':
        yield hg_root(path) or path, ('tree', '')
    elif action in ('bookmark', 'bookmarks', 'book', 'bo'):
        if any(a in ('--rename', '-m', '--delete', '-d') for a in args):
            for name in names:
                yield path, ('bookmark', name)
        elif (names and not any(a in ('-i', '--inactive', '-T', '--template') for a in args)
              or not names and any(a in ('-i', '--inactive') for a in args)):
            yield path, None
    elif (action in ('update', 'up', 'checkout', 'co', 'goto', 'rebase')
          or action == 'branch' and (names or '-C' in args or '--clean' in args)
          or action == 'pull' and any(a in ('-u', '--update') for a in args)):
        yield path, None


def _verify(changes, rows: dict) -> None:
    for path, ref in changes:
        if ref is None:
            require(not pins.check(path, rows=rows), pins.LOCKED, 409)
            continue
        if ref == ('tree', ''):
            pins.removable(path, rows=rows)
            continue
        if ref == ('record', ''):
            folder = path.parent if path.name == pins.FILE else path
            require(folder.name not in rows, pins.LOCKED, 409)
            continue
        actual = pins.inspect(path)
        removing = isinstance(ref, tuple) and ref[0] == 'worktree'
        for item in rows.values():
            if item.get('pending') or (not removing and item['level'] != 'all'):
                continue
            target = item['target']
            if isinstance(ref, tuple) and ref[0] == 'bookmark':
                if target['tree'] == actual.get('tree'):
                    require(target.get('bookmark') != ref[1], pins.LOCKED, 409)
            elif actual.get('store') == target['store']:
                affected = (Path(target['root']).match(ref[1]) if removing and ref[1] not in ('', '.')
                            else target.get('branch') == ref)
                require(not affected, pins.LOCKED, 409)


@contextlib.contextmanager
def command_scope(command: str, cwd: Path, folder: Path):
    changes = [change for parts in _commands(command, cwd, folder) for change in _changes(*parts)]
    with pins.changing(*(p for p, _ in changes)) if changes else contextlib.nullcontext():
        rows = pins.records()
        pins.check(cwd, folder, rows=rows)
        if changes and rows:
            _verify(changes, rows)
        yield bool(changes)


class CheckoutAgent(Agent):
    """Keep runtime execution, cancellation, and the user's pre/post hooks intact on allowed calls."""
    failed_batch: int | None = None

    def tool_bash(self, args: dict, k: int) -> str:
        turn = self.meta['turn']
        if self.failed_batch == turn:
            return 'Not run: a checkout operation was refused. Check the current folder before retrying.'
        return self._checked_bash(args, k)

    def _checked_bash(self, args: dict, k: int) -> str:
        turn = self.meta['turn']
        command = str(args.get('command') or '')
        cwd = Path(self.cfg.get('workdir') or '/app')
        try:
            with command_scope(command, cwd, self.h) as switching:
                result = super().tool_bash(args, k)
                if switching and not result.rpartition('\n')[2].startswith('[exit 0,'):
                    self.failed_batch = turn
            # A user hook or script can move HEAD even if the visible command was just a test.
            pins.check(Path(self.cfg.get('workdir') or cwd), self.h)
        except WorkbenchError as exc:
            self.failed_batch = turn
            return f'Checkout protection: {exc}'
        return result
