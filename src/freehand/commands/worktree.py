"""Create a managed checkout for a child or the current conversation. No polling or integration."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import urlsplit

from freehand import conversation_branch, conversation_tree, daemon, git_worktrees, gitflow, hgflow, hgshares
from freehand import merge_target, session
from freehand import checkout_guard, workbench
from freehand.commands import model_selection
from freehand.extensions import read_only
from freehand.runtime import auth, osutil
from freehand.vcs import hg, hg_root
from freehand.workbench import git


DUPLICATE = 'Handoff already recorded. Check its conversation or checkout. Not resending.'


class HandoffError(workbench.WorkbenchError):
    """Only messages written for the user; never expose subprocess or hook diagnostics."""
    def __init__(self, message: str):
        super().__init__(message, 409, code='handoff')


def check(ok, message: str) -> None:
    if not ok:
        raise HandoffError(message)


def request_id(root: Path, name: str, sender: str | None, *, switch: bool) -> str:
    key = b'\0'.join((os.fsencode(root), name.encode(), (sender or '').encode(), b'switch' if switch else b'child'))
    return hashlib.sha256(key).hexdigest()[:20]


def read_receipt(path: Path) -> dict:
    check(path.is_file() and not path.is_symlink(), 'No such handoff.')
    data = json.loads(path.read_text(encoding='utf-8'))
    check(data['id'] == path.stem, 'Handoff ID mismatch.')
    if 'sid' in data:
        check(re.fullmatch(r'[A-Za-z0-9_-]+', data['sid']), 'Invalid conversation ID.')
    return data


def report(data: dict) -> None:
    data = data.copy()
    if 'sid' in data:
        folder = session.sessions_dir() / data['sid']
        check(not folder.is_symlink(), 'Invalid conversation directory.')
        info = session.info(folder)
        data.update(session_status=info.get('meta', {}).get('status', 'not_started' if info else 'missing'),
                    running=workbench.locked(folder), has_messages=bool(info.get('has_messages')))
    print(json.dumps(data, ensure_ascii=False), flush=True)


def check_duplicate(path: Path, *, show: bool = True) -> None:
    if not os.path.lexists(path):
        return
    data = read_receipt(path)
    # A claimed handoff cannot create anything until it records 'creating'. A live owner still holds the lock.
    if data['phase'] == 'claimed' and osutil.can_lock() and 'tree' not in data and 'sid' not in data:
        return
    # Unknown delivery is never retried. A switch's source conversation is not a resource it created.
    if data['phase'] in ('started', 'creation_failed', 'switch_cancelled', 'switch_failed', 'switched'):
        tree = data.get('tree')
        child = data.get('sid') if data.get('child') is not False else None
        if not (tree and os.path.lexists(tree)) and not (child and os.path.lexists(session.sessions_dir() / child)):
            return
    if show:
        report(data)
    if data['phase'] == 'delivery_unconfirmed':
        raise HandoffError('Delivery unconfirmed. Check the existing conversation. Not resending.')
    raise HandoffError(DUPLICATE)


@contextmanager
def claim(path: Path, record: dict):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = path.with_suffix('.lock')
    check(not osutil.is_link(lock), 'Task records cannot be redirected through a link.')
    with lock.open('a+') as owner:
        with checkout_guard.publication():
            check_duplicate(path, show=False)
            try:
                osutil.lock(owner, blocking=False)
            except BlockingIOError:
                raise HandoffError(DUPLICATE) from None
            session._atomic_write_json(path, record)
        yield


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser('worktree', help='create a separate checkout for a new or current conversation')
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    new = actions.add_parser('start', help='hand off stdin to a child or switch after this turn')
    new.add_argument('name', help='conversation, working folder and branch name')
    new.add_argument('--bookmark', action='store_true', help='Hg: use a private bookmark instead of a named branch')
    new.add_argument('--title', help='override the conversation title')
    new.add_argument('--base', help='starting revision (default: parent checkout commit, otherwise current commit)')
    new.add_argument('--connection', help='saved connection ID or unique name (default: initiating conversation)')
    models = new.add_mutually_exclusive_group()
    models.add_argument('--model', help='candidate on the selected connection (see freehand models --json)')
    models.add_argument('--manual-model', help='explicit user-specified ID on this connection, not verified')
    new.add_argument('--effort', help='reasoning level supported by the chosen model')
    new.add_argument('-s', '--no-child', action='store_true', help='switch this conversation after its turn')
    targets = new.add_mutually_exclusive_group()
    targets.add_argument('--mainline', help='local Git branch or active Hg branch, bookmark or checkout path')
    targets.add_argument('--no-mainline', action='store_const', dest='mainline', const='', help='select no mainline')
    actions.add_parser('status', help='read delivery and conversation status').add_argument('task')


def command(args: argparse.Namespace) -> int:
    try:
        state = auth.home().resolve() / 'worktree-tasks'
        check(not state.is_symlink(), 'Task records cannot be redirected through a link.')
        if args.operation == 'start':
            start(state, args)
        else:
            check(re.fullmatch('[0-9a-f]{20}', args.task), 'Invalid handoff ID.')
            report(read_receipt(state / (args.task + '.json')))
    except (HandoffError, model_selection.SelectionError, conversation_tree.TreeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Service URLs and arbitrary hook output must not leak into the parent conversation.
        print(f'Handoff stopped ({type(exc).__name__}). Check the task status before retrying.', file=sys.stderr)
        return 1
    return 0


def origin(cwd: Path, current: str | None) -> tuple[Path, Path, str, str | None]:
    """Keep ownership and deduplication on the main repository, but read HEAD from the parent's live checkout."""
    repo = hg_root(cwd)
    here = repo or session.git_root(cwd)
    check(here, 'Start from a Git or Mercurial repository.')
    if repo:
        root = hgshares.main_root(here)
    else:
        try:
            rows = workbench.registered_worktrees(here)
        except workbench.WorkbenchError:
            raise HandoffError('Cannot verify worktrees. Check that Git on PATH supports worktree list -z.') from None
        check(rows, 'Cannot identify the main Git checkout.')
        root = Path(rows[0]['path']).resolve()
    check(session.trust(root) is True, 'Start from a trusted project.')
    kind = 'hg' if repo else 'git'
    if not current:
        check(here == root, 'Start from the main checkout outside a conversation.')
        return root, root, kind, None
    folder = Path(current).resolve()
    check(folder.parent == session.sessions_dir().resolve(), 'The parent belongs to a different Freehand instance.')
    try:
        info = conversation_tree.member(folder.name, str(root))
    except conversation_tree.TreeError:
        raise HandoffError('Choose a parent conversation in this project.') from None
    config = workbench.read_json(folder / 'config.json')
    if config.get('read_only'):
        # A flow owns the checkout even if its current stage happens to be read-only.
        conversation_tree.parent_metadata(folder.name)
        raise HandoffError(read_only.BLOCKED)
    source = Path(info['cwd'])
    check(here in (root, source) and source.is_dir() and source.resolve() == source
          and config.get('workdir') == str(source),
          'Parent checkout changed or is unavailable. Check the parent conversation.')
    if source != root:
        if repo:
            hgshares._selectable(root, source, workbench.read_json(hgshares.registry(root)))
        else:
            check(any(Path(row['path']) == source for row in rows) and workbench.same_repository(root, source),
                  'The parent checkout is not a worktree of this project.')
    return root, source, kind, folder.name


def revision(source: Path, kind: str, base: str | None) -> str:
    try:
        if kind == 'hg':
            return hgflow.revision(source, base or '.')[0]
        return git(source, 'rev-parse', '--verify', '--end-of-options', (base or 'HEAD') + '^{commit}').strip()
    except ValueError:
        raise HandoffError('Cannot resolve the starting commit. Check --base and repository history.') from None


def mainline(root: Path, kind: str, name: str, target: str | None) -> dict | None:
    if target is None:
        return None  # The existing merge menu supplies its normal default.
    if kind == 'hg':
        from freehand import hg_merge_target
        try:
            return {'hg': hg_merge_target.resolve(root, target) if target else {}}
        except workbench.WorkbenchError as exc:
            raise HandoffError('Choose a unique Hg branch, active bookmark or registered checkout path.') from exc
    if target:
        heads, _ = merge_target.local_heads(root)
        check(target in heads and target != name, 'Choose another local Git branch as the mainline.')
    return {'target': target}


def plan(path: Path, root: Path, kind: str, name: str, base: str, bookmark: bool, target: str | None,
         **fields) -> tuple[dict, dict | None]:
    if kind == 'git':
        try:
            gitflow.check_new_branch(root, name)
        except workbench.WorkbenchError as exc:
            raise HandoffError('Branch already exists.' if exc.status == 409 else 'Invalid Git branch name.') from None
    elif bookmark:
        check(name not in hg(root, 'bookmarks', '-T', '{bookmark}\\n').splitlines(), 'Bookmark already exists.')
    selection = mainline(root, kind, name, target)
    record = dict(id=path.stem, name=name, main=str(root), vcs=kind, base=base, **fields)
    if kind == 'hg':
        record['bookmark'] = name if bookmark else None
    if target is not None:
        record['mainline'] = target
    return record, selection


def create(record: dict, *, receipt: Path | None = None, **child) -> Path:
    """Return the new conversation folder, or just the checkout for an after-turn switch."""
    if receipt is not None:
        record['phase'] = 'creating'
        session._atomic_write_json(receipt, record)
    root, name, base = Path(record['main']), record['name'], record['base']
    if record['vcs'] == 'hg':
        spec = dict(vcs='hg', mode='bookmark' if record['bookmark'] else 'branch', branch=name, base=base)
        if child:
            return hgshares.bind(root, spec, prefer_name=True, **child)
        with hgshares.writing(root) as (main, records):
            return hgshares.create(root, main, records, spec, prefer_name=True)
    tree = gitflow.add_worktree(root, name, base, prefer_name=True)
    if not child:
        return tree
    record['tree'] = str(tree)
    return session.create(tree, interactive=True, web=True, worktree=dict(project=root, branch=name, base=base),
                          **child)


def verify(record: dict) -> str:
    """Check the managed checkout at the point of use, not at each intermediate step."""
    tree, root = Path(record['tree']), Path(record['main'])
    if record['vcs'] == 'git':
        git_worktrees.verified(root, tree, expected=(record['name'], record['base']))
        return record['name']
    share = hgshares.verified(root, tree, workbench.read_json(hgshares.registry(root)))
    check(share.get('managed') and tree.parent == auth.home().resolve() / 'worktrees/hg', 'Unexpected Share.')
    here = hgflow.current(tree)
    check((here['bookmark'] or None) == record['bookmark'] and here['node'] == record['base']
          and (record['bookmark'] or here['branch'] == record['name']),
          'New Share branch, bookmark or revision changed.')
    return here['branch']


def valid_name(name: str) -> bool:
    # The task name also becomes a single directory component. Git/Hg validate their own reference names.
    return (isinstance(name, str) and all(part not in ('', '.', '..') for part in name.split('/'))
            and checkout_guard.valid_directory(name.replace('/', '-')))


def local_service() -> dict:
    server = daemon.read_state()
    url = urlsplit(server['url']) if server else None
    check(url and url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port
          and url.path in ('', '/') and not url.username and daemon.ping(server),
          'Open the Freehand desktop app or background service for this instance first.')
    return server


def start(state: Path, args: argparse.Namespace) -> None:
    name = args.name
    if args.no_child:
        check(args.title is None, '--title only applies to a new conversation.')
        check(all(v is None for v in (args.connection, args.model, args.manual_model, args.effort)),
              'Connection, model and effort options only apply to a new conversation.')
    else:
        title = name if args.title is None else ' '.join(args.title.split())
        message = sys.stdin.read(32001)
        check(message.strip() and len(message) <= 32000 and 0 < len(title) <= 100, 'Supply a valid message and title.')
    check(valid_name(name), 'Choose a valid checkout name, for example JIRA-123 or feature/history.')
    check(args.base is None or args.base.strip(), 'Choose a revision or omit --base.')
    cwd = Path.cwd()
    root, source, kind, parent = origin(cwd, os.environ.get('FREEHAND_SESSION'))
    check(not args.no_child or parent, '--no-child requires an active web or desktop conversation.')
    check(not state.parent.is_relative_to(root), 'Choose a Freehand home outside the repository.')
    check(not args.bookmark or kind == 'hg', '--bookmark requires a Mercurial repository.')
    task = request_id(root, name, parent, switch=args.no_child)
    path = state / (task + '.json')
    check_duplicate(path)
    server = local_service()
    if args.no_child:
        from freehand.commands import worktree_switch
        print('Task ID:', task, file=sys.stderr, flush=True)
        worktree_switch.request(server, parent, source, task, args)
        report(read_receipt(path))
        return
    metadata = conversation_tree.parent_metadata(parent)
    # Explicit relative revisions and Hg bookmarks belong to the invoking checkout.
    base = revision(cwd if args.base else source, kind, args.base)
    record, selection = plan(path, root, kind, name, base, args.bookmark, args.mainline,
                             title=title, parent=parent, phase='claimed')
    connection, overrides = model_selection.select(cwd, args.model, args.effort, manual=args.manual_model,
                                                   connection=args.connection)
    if args.manual_model is not None:
        print('Manual model: availability on this connection is unverified.', file=sys.stderr)
    with claim(path, record):
        print('Task ID:', task, file=sys.stderr, flush=True)
        try:
            folder = create(record, receipt=path, connection=connection, overrides=overrides, metadata=metadata)
            record['sid'] = folder.name
            prepare(folder, record, connection, overrides, args.effort, selection)
        except (OSError, ValueError, TypeError, KeyError, RuntimeError, KeyboardInterrupt) as exc:
            record['phase'] = 'creation_failed'
            session._atomic_write_json(path, record)
            report(record)
            if isinstance(exc, (HandoffError, KeyboardInterrupt)):
                raise
            raise HandoffError('Creation failed before delivery. Check the checkout and branch. '
                               'No message sent.') from None
    # A timeout is not proof of non-delivery. Record the session before the only send attempt.
    record['phase'] = 'delivery_unconfirmed'
    session._atomic_write_json(path, record)
    try:
        response = daemon._call(server, f'/api/sessions/{folder.name}/message', {'text': message}, timeout=30)
    except (OSError, ValueError, http.client.HTTPException):
        response = None
    check(isinstance(response, dict) and response.get('result') == 'started',
          f'Start unconfirmed. Check conversation {folder.name} or worktree status {task}. Do not resend.')
    record['phase'] = 'started'
    session._atomic_write_json(path, record)
    report(record)


def prepare(folder: Path, record: dict, connection: dict, overrides: dict, requested: str | None,
            selection: dict | None) -> None:
    info = session.info(folder)
    record.setdefault('tree', info['cwd'])
    config = workbench.read_json(folder / 'config.json')
    check(config.get('connection_id') == connection['connection_id'] and config.get('model') == overrides['model'],
          'New conversation model or connection mismatch. Not sending.')
    effort = config['reasoning_effort'] if session.model_efforts(config) else None
    check(requested is None or requested == effort, 'Reasoning effort changed. Not sending.')
    record.update(connection=config['connection_id'], model=config['model'], effort=effort)
    check(info.get('tree_parent') == record['parent'] and info['project'] == record['main']
          and info['cwd'] == config.get('workdir') == record['tree'] and info['worktree']['base'] == record['base'],
          'New conversation or checkout mismatch. Not sending.')
    branch = verify(record)
    check(info['worktree']['branch'] == (record.get('bookmark') or branch), 'New conversation branch mismatch.')
    if selection is not None:
        conversation_branch.save_merge(folder, selection)
    session.set_title(folder, record['title'])
