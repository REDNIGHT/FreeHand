"""Create a managed checkout for a child or the current conversation. No polling or integration."""
from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from urllib.parse import urlsplit

from freehand import conversation_tree, daemon, git_worktrees, gitflow, hgflow, hgshares, merge_target, session
from freehand import workbench
from freehand.commands import model_selection
from freehand.runtime import auth
from freehand.vcs import hg, hg_root
from freehand.workbench import git


class HandoffError(ValueError):
    pass


def check(ok, message: str) -> None:
    if not ok:
        raise HandoffError(message)


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser('worktree', help='create a separate checkout for a new or current conversation')
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    new = actions.add_parser('start', help='hand off stdin to a child or switch after this turn')
    new.add_argument('name', help='conversation, working folder and Git branch name')
    new.add_argument('--bookmark', action='store_true', help='Hg only: create an independent bookmark with this name')
    new.add_argument('--title', help='override the conversation title')
    new.add_argument('--base', help='starting revision (default: parent checkout commit, otherwise current commit)')
    new.add_argument('--model', help='model on the initiating connection (see freehand models --json)')
    new.add_argument('--effort', help='reasoning level supported by the chosen model')
    new.add_argument('--no-child', action='store_true', help='switch this active web conversation after its turn')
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
            status(state, args.task)
    except (HandoffError, model_selection.SelectionError) as exc:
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
    source = Path(info['cwd'])
    check(here in (root, source) and source.is_dir() and source.resolve() == source
          and workbench.read_json(folder / 'config.json').get('workdir') == str(source),
          'Parent checkout changed or is unavailable. Check the parent conversation.')
    if source != root:
        if repo:
            hgshares._selectable(root, source, workbench.read_json(hgshares.registry(root)))
        else:
            check(any(Path(row['path']) == source for row in rows) and workbench.same_repository(root, source),
                  'The parent checkout is not a worktree of this project.')
    return root, source, kind, folder.name


def claim(path: Path, record: dict) -> None:
    # Publish a complete receipt without replacing a concurrent sender's claim.
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', encoding='utf-8') as file:
        json.dump(record, file, ensure_ascii=False)
        file.flush()
        try:
            os.link(file.name, path)
        except FileExistsError:
            raise HandoffError(f'Task {path.stem} already exists. Not resending.') from None


def status(state: Path, task: str) -> None:
    check(re.fullmatch('[0-9a-f]{20}', task), 'Invalid task ID.')
    path = state / (task + '.json')
    check(path.is_file() and not path.is_symlink(), 'No such task.')
    record = json.loads(path.read_text(encoding='utf-8'))
    check(record['id'] == task, 'Task ID mismatch.')
    if 'sid' in record:
        sid = record['sid']
        check(re.fullmatch(r'[A-Za-z0-9_-]+', sid), 'Invalid conversation ID.')
        folder = session.sessions_dir() / sid
        check(not folder.is_symlink(), 'Invalid conversation directory.')
        info = session.info(folder)
        record.update(session_status=info.get('meta', {}).get('status', 'not_started' if info else 'missing'),
                      running=workbench.locked(folder), has_messages=bool(info.get('has_messages')))
    print(json.dumps(record, ensure_ascii=False), flush=True)


def revision(root: Path, source: Path, kind: str, name: str, base: str | None, *, bookmark: bool) -> str:
    if kind == 'hg':
        if bookmark:
            hgflow.check_name(root, name)
            check(name not in hg(root, 'bookmarks', '-T', '{bookmark}\\n').splitlines(), 'Bookmark already exists.')
        return hgflow.revision(source, base or '.')[0]
    git(root, 'check-ref-format', '--branch', name)
    check(not git(root, 'branch', '--list', name), 'Branch already exists.')
    return git(source, 'rev-parse', '--verify', '--end-of-options', (base or 'HEAD') + '^{commit}').strip()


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


def create(root: Path, record: dict, connection: dict, overrides: dict) -> Path:
    name, base = record['name'], record['base']
    metadata = conversation_tree.parent_metadata(record['parent'])
    if record['vcs'] == 'hg':
        data = dict(vcs='hg', mode='bookmark' if record['bookmark'] else 'folder', branch=name, base=base)
        return hgshares.bind(root, data, metadata=metadata, prefer_name=True, connection=connection,
                             overrides=overrides)
    tree = git_checkout(root, name, base)
    return session.create(tree, interactive=True, web=True, metadata=metadata,
                          connection=connection, overrides=overrides,
                          worktree=dict(project=root, branch=name, base=base))


def git_checkout(root: Path, name: str, base: str) -> Path:
    tree = gitflow.new_worktree(root, name, base, prefer_name=True)
    git_worktrees.verified(root, tree)
    check(git(tree, 'branch', '--show-current').strip() == name and git(tree, 'rev-parse', 'HEAD').strip() == base,
          'The new Git branch or revision changed.')
    return tree


def task_id(root: Path, name: str) -> str:
    return hashlib.sha256(os.fsencode(root) + b'\0' + name.encode()).hexdigest()[:20]


def valid_name(name: str) -> bool:
    return bool(isinstance(name, str) and re.fullmatch(r'[a-z一-鿿][a-z0-9一-鿿_./-]{0,75}', name)
                and not name.endswith('/') and '..' not in name)


def start(state: Path, args: argparse.Namespace) -> None:
    name = args.name
    title = name if args.title is None else ' '.join(args.title.split())
    check(not args.no_child or args.title is None, '--title only applies to a new conversation.')
    check(not args.no_child or (args.model is None and args.effort is None),
          '--model and --effort only apply to a new conversation.')
    message = '' if args.no_child else sys.stdin.read(32001)
    check(args.no_child or (message.strip() and len(message) <= 32000 and 0 < len(title) <= 100),
          'Supply a valid message and title.')
    check(valid_name(name),
          'Choose a short task name, for example history-autoload or 历史自动加载.')
    check(args.base is None or args.base.strip(), 'Choose a revision or omit --base.')
    cwd = Path.cwd()
    root, source, kind, parent = origin(cwd, os.environ.get('FREEHAND_SESSION'))
    check(not args.no_child or parent, '--no-child requires an active web or desktop conversation.')
    check(not state.parent.is_relative_to(root), 'Choose a Freehand home outside the repository.')
    check(not args.bookmark or kind == 'hg', '--bookmark requires a Mercurial repository.')
    task = task_id(root, name)
    path = state / (task + '.json')
    if path.exists():
        status(state, task)
        raise HandoffError('Task already exists. Not resending.')
    server = daemon.read_state()
    url = urlsplit(server['url']) if server else None
    check(url and url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port
          and url.path in ('', '/') and not url.username and daemon.ping(server),
          'Open the Freehand desktop app or background service for this instance first.')
    # Explicit relative revisions and Hg bookmarks belong to the invoking checkout.
    base = revision(root, cwd if args.base else source, kind, name, args.base, bookmark=args.bookmark)
    record = dict(id=task, name=name, title=title, parent=parent, vcs=kind, main=str(root), base=base, phase='creating')
    if kind == 'hg':
        record['bookmark'] = name if args.bookmark else None
    if args.no_child:
        from freehand.commands import worktree_switch
        print('Task ID:', task, file=sys.stderr, flush=True)
        worktree_switch.request(server, record, source, args.mainline)
        status(state, task)
        return
    connection, overrides = model_selection.select(cwd, args.model, args.effort)
    selection = mainline(root, kind, name, args.mainline)
    if selection is not None:
        record['mainline'] = args.mainline
    claim(path, record)
    print('Task ID:', task, file=sys.stderr, flush=True)
    folder = create(root, record, connection, overrides)
    config = workbench.read_json(folder / 'config.json')
    check(config.get('connection_id') == connection['connection_id'] and config.get('model') == overrides['model'],
          'New conversation model or connection mismatch. Not sending.')
    effort = config['reasoning_effort'] if session.model_efforts(config) else None
    check(args.effort is None or args.effort == effort, 'Reasoning effort changed. Not sending.')
    record.update(model=config['model'], effort=effort)
    info = session.info(folder)
    tree = Path(info['cwd'])
    check(info.get('tree_parent') == parent and info['project'] == str(root) and tree != root
          and tree.is_relative_to(state.parent / 'worktrees') and tree.is_dir() and tree.resolve() == tree
          and info['worktree']['base'] == base, 'New conversation or checkout mismatch. Not sending.')
    branch = name
    if kind == 'hg':
        here = hgflow.current(tree)
        check((here['bookmark'] or None) == record['bookmark'] and here['node'] == base,
              'New Share bookmark or revision mismatch. Not sending.')
        branch = here['bookmark'] or here['branch']
    check(info['worktree']['branch'] == branch, 'New conversation branch mismatch. Not sending.')
    if selection is not None:
        session._atomic_write_json(folder / merge_target.FILE, selection)
    session.set_title(folder, title)
    # A timeout is not proof of non-delivery. Record the session before the only send attempt.
    record.update(tree=str(tree), sid=folder.name, phase='delivery_unconfirmed')
    session._atomic_write_json(path, record)
    try:
        response = daemon._call(server, f'/api/sessions/{folder.name}/message', {'text': message}, timeout=30)
    except (OSError, ValueError, http.client.HTTPException):
        response = None
    check(isinstance(response, dict) and response.get('result') == 'started',
          f'Start unconfirmed. Check conversation {folder.name} or worktree status {task}. Do not resend.')
    session._atomic_write_json(path, dict(record, phase='started'))
    status(state, task)
