"""Explicit handoff to a fresh web conversation, with local, tested fast-forward integration only."""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import urlsplit

from freehand import conversation_tree, daemon, gitflow, hgflow, hgshares, session, workbench
from freehand.runtime import auth
from freehand.vcs import hg, hg_root


class TaskError(ValueError):
    pass


def check(ok, message: str) -> None:
    if not ok:
        raise TaskError(message)


def register(sub: argparse._SubParsersAction) -> None:
    parser = sub.add_parser('worktree-task', help='hand off a plan to a new conversation in its own checkout')
    parser.set_defaults(func=command)
    actions = parser.add_subparsers(dest='operation', required=True)
    new = actions.add_parser('start', help='read a confirmed plan from stdin and start it once',
                             description='Run in the trusted main checkout with the Freehand background service open. '
                                         'By default finish can fast-forward the target after acceptance tests.')
    new.add_argument('name', help='new Git branch or independent Hg bookmark, e.g. feature/history')
    new.add_argument('--title', required=True, help='new conversation title')
    new.add_argument('--target', required=True, help='confirmed current main branch or active Hg bookmark')
    new.add_argument('--no-merge', action='store_true', help='do not authorize integration')
    actions.add_parser('status', help='read a task without sending or merging').add_argument('task')
    done = actions.add_parser('finish', help='retest the committed task tip and fast-forward the unchanged target',
                              usage='%(prog)s TASK -- COMMAND [ARG ...]')
    done.add_argument('task')
    done.add_argument('test', nargs=argparse.REMAINDER)


def command(args: argparse.Namespace) -> int:
    try:
        if args.operation == 'start':
            start(args)
        elif args.operation == 'finish':
            finish(args)
        else:
            report(read(args.task))
    except TaskError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        # Never include a service URL, request body or arbitrary hook output in the transcript.
        print(f'操作暂停（{type(exc).__name__}）。请保留现场并查询任务状态，不要重复派发。', file=sys.stderr)
        return 1
    return 0


def state() -> Path:
    path = auth.home().resolve() / 'worktree-tasks'
    check(not path.is_symlink(), '状态目录不能是链接。')
    return path


def path_for(task: str) -> Path:
    check(re.fullmatch('[0-9a-f]{20}', task), '无效的任务 ID。')
    return state() / (task + '.json')


def save(job: dict, phase: str) -> None:
    job['phase'] = phase
    session._atomic_write_json(path_for(job['id']), job)


def read(task: str) -> dict:
    path = path_for(task)
    check(path.is_file() and not path.is_symlink(), '未找到任务记录。')
    job = json.loads(path.read_text(encoding='utf-8'))
    check(job['id'] == task, '记录不匹配。')
    return job


@contextlib.contextmanager
def lock(root: Path):
    # Coordinate with the standalone skill too. Closing the descriptor releases either OS lock after a crash.
    folder = state()
    folder.mkdir(mode=0o700, exist_ok=True)
    key = hashlib.sha256(os.fsencode(root)).hexdigest()
    with (folder / (key + '.lock')).open('a+b') as stream:
        try:
            if os.name == 'nt':
                import msvcrt
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise TaskError('无法锁定此项目，请稍后核对任务状态。') from None
        yield


def busy(folder: Path) -> bool:
    if session.fcntl:
        return workbench.locked(folder)
    # On systems without session locks, err on the side of preserving an apparently active checkout.
    return workbench.read_json(folder / '.state/meta.json').get('status') == 'running'


def report(job: dict) -> None:
    data = dict(job)
    if 'sid' in job:
        folder = session.sessions_dir() / job['sid']
        info = session.info(folder)
        data.update(session_status=info.get('meta', {}).get('status', 'not_started' if info else 'missing'),
                    running=busy(folder), has_messages=bool(info.get('has_messages')))
    print(json.dumps(data, ensure_ascii=False), flush=True)


def git(root: Path, *args: str) -> str:
    return workbench.git(root, *args, timeout=120).strip()


def primary(cwd: Path) -> tuple[str, Path]:
    root = hg_root(cwd)
    if root:
        check(hgshares.main_root(root) == root, '请从 Hg 主目录派发，不从 Share 递归派发。')
        return 'hg', root
    root = session.git_root(cwd)
    check(root and workbench.git_root(cwd) == root, '请在主 Git 工作目录或主 Hg 仓库中执行。')
    # Unlike a worktree listing for display, an unreadable listing must not default to the current checkout.
    common = workbench.read_git(root, 'rev-parse', '--git-common-dir', names=[]).strip()
    local = workbench.read_git(root, 'rev-parse', '--absolute-git-dir', names=[]).strip()
    check(common and local and (root / common).resolve() == Path(local).resolve(), '请从 Git 主工作目录派发。')
    return 'git', root


def clean(root: Path, kind: str) -> list[str]:
    """Keep the original skill's [revision, branch, bookmark] format for existing records."""
    if kind == 'hg':
        check(hg_root(root) == root, 'Hg 工作目录不匹配。')
        for name in ('rebasestate', 'graftstate', 'shelvedstate', 'histedit-state', 'updatestate', 'merge/state'):
            check(not (root / '.hg' / name).exists(), 'Hg 有未完成操作。')
        here = hgflow.clean(root)
        check(here['rev'] >= 0, '需要初始提交。')
        return [here['node'], here['branch'], here['bookmark'] or '']
    check(kind == 'git' and workbench.git_root(root) == root, 'Git 工作目录不匹配。')
    meta = Path(git(root, 'rev-parse', '--absolute-git-dir'))
    for name in ('MERGE_HEAD', 'REVERT_HEAD', 'CHERRY_PICK_HEAD', 'rebase-merge', 'rebase-apply', 'sequencer',
                 'BISECT_START', 'index.lock'):
        check(not (meta / name).exists(), 'Git 有未完成操作。')
    check(not git(root, 'status', '--porcelain', '--untracked-files=normal', '--ignore-submodules=none'),
          '目录不干净，请保留并处理已有改动。')
    branch = git(root, 'branch', '--show-current')
    check(branch, '不能使用游离 HEAD。')
    return [git(root, 'rev-parse', 'HEAD'), branch, '']


def issuing_parent(root: Path) -> str | None:
    current = os.environ.get('FREEHAND_SESSION')
    if not current:
        return None
    folder = Path(current).resolve()
    check(folder.parent == session.sessions_dir().resolve(), '发起对话不属于当前 Freehand 实例。')
    try:
        info = conversation_tree.member(folder.name, str(root))
    except conversation_tree.TreeError:
        raise TaskError('发起对话不存在或不属于当前项目。') from None
    check(not info.get('archived') and not info.get('worktree_task'), '归档或执行任务的对话不能派发任务。')
    return folder.name


def service() -> dict:
    server = daemon.read_state()
    url = urlsplit(server['url']) if server else None
    check(url and url.scheme == 'http' and url.hostname == '127.0.0.1' and url.port and url.path in ('', '/')
          and not url.username and daemon.ping(server), '请先打开当前实例的 Freehand 桌面端或后台服务。')
    return server


def message(job: dict, plan: str) -> str:
    cmd = f"{session.own_command()} worktree-task finish {job['id']}"
    merge = (f'全部实现、审查和验收通过并提交后，在独立工作树根目录运行 {cmd} -- 实际验收程序 参数…，'
             '替换为真实回归命令及参数，不要用空操作。它会重新测试，成功后才按已锁定的版本快进合回主线。'
             '若主线变动、冲突、测试失败或用户撤销授权，停止合并，保留成果，说明原因。不得绕过合并助手。'
             if job['merge'] else '只提交并汇报，用户不允许合并。')
    return f'''独立工作树任务：{job['title']}。用户已授权直接开始实现，不要只给方案，不要递归派发。
任务 ID：{job['id']}。工作目录：{job['tree']}。分支或独立书签：{job['name']}。
从 {job['main']} 的 {job['target']} @ {job['base'][0]} 创建。
先核对目录、版本及项目规范。只在独立工作树内开发和测试，只提交自己的修改。不要直接操作主目录或其他会话。
不推送、发布、安装或删除工作树，不自动改写历史。禁止读取凭据、触碰真实用户数据；测试使用隔离数据和模拟服务。
以下为已确认的方案与验收要求：
{plan}

交付约束：{merge} 用用户的语言汇报改动、测试结果、提交号、合并状态及剩余问题。'''


def start(args: argparse.Namespace) -> None:
    plan = sys.stdin.read(32001)
    title = ' '.join(args.title.split())
    name = args.name
    check(plan.strip() and len(plan) <= 32000 and 0 < len(title) <= 100, '请提供明确方案和标题。')
    check(re.fullmatch('[a-z][a-z0-9_./-]{0,75}', name) and not name.endswith('/') and '..' not in name,
          '任务名请用小写字母开头，示例 feature/my-task。')
    kind, root = primary(Path.cwd())
    check(session.trust(root) is True, '请先在 Freehand 中确认信任该项目。')
    home = auth.home().resolve()
    check(not home.is_relative_to(root) and (home / 'worktrees').resolve() == home / 'worktrees',
          '工作树或会话数据不能建在仓库中或通过链接重定向。')
    check(name != args.target, '任务分支名不能与目标同名。')
    task = hashlib.sha256(os.fsencode(root) + b'\0' + name.encode()).hexdigest()[:20]
    with lock(root):
        parent = issuing_parent(root)
        if path_for(task).exists():
            report(read(task))
            raise TaskError('同名任务已登记，未重复创建或发送。请核对状态。')
        server = service()
        base = clean(root, kind)
        check(args.target == (base[2] or base[1]), '主目录当前分支或活动书签与指定目标不一致，不自动切换。')
        if kind == 'git':
            check(not git(root, 'branch', '--list', name), '同名 Git 分支已存在。')
            git(root, 'check-ref-format', '--branch', name)
        else:
            hgflow.check_name(root, name)
            check(name not in hg(root, 'bookmarks', '-T', '{bookmark}\\n').splitlines(), '同名 Hg 书签已存在。')
        job = dict(id=task, title=title, vcs=kind, main=str(root), base=base, target=args.target, name=name,
                   merge=not args.no_merge, parent=parent)
        save(job, 'creating')
        print('任务 ID:', task, file=sys.stderr, flush=True)
        metadata = dict(conversation_tree.parent_metadata(parent), worktree_task=task)
        if kind == 'git':
            tree = gitflow.new_worktree(root, name, base[0])
            folder = session.create(tree, interactive=True, web=True, metadata=metadata,
                                    worktree={'project': root, 'branch': name, 'base': base[0]})
        else:
            share = dict(vcs='hg', mode='bookmark', branch=name, base=base[0])
            folder = hgshares.bind(root, share, metadata=metadata)
        info = session.info(folder)
        tree = Path(info['cwd'])
        job.update(tree=str(tree), sid=folder.name)
        save(job, 'created')
        check(info.get('tree_parent') == parent and issuing_parent(root) == parent, '发起对话已变化，任务未发送。')
        check(info['project'] == str(root) and tree != root and tree.is_relative_to(home / 'worktrees'),
              '工作树归属不正确。')
        expected = [base[0], name, ''] if kind == 'git' else [base[0], base[1], name]
        check(clean(tree, kind) == expected and clean(root, kind) == base, '初始目录或版本不正确。')
        session.set_title(folder, title)
        # A timeout can mean the server already accepted the message. Never resend automatically.
        save(job, 'delivery_unconfirmed')
        try:
            response = daemon._call(server, '/api/sessions/' + folder.name + '/message',
                                    {'text': message(job, plan.strip())}, timeout=30)
        except (OSError, ValueError, http.client.HTTPException):
            response = None
        check(isinstance(response, dict) and response.get('result') == 'started',
              f'未确认启动，不重发。请检查对话 {folder.name} 或运行 worktree-task status {task}。')
        save(job, 'started')
        report(job)


def validate(job: dict) -> str:
    root, tree, kind = Path(job['main']), Path(job['tree']), job['vcs']
    check(root.resolve() == root and tree.resolve() == tree
          and tree.is_relative_to(auth.home().resolve() / 'worktrees'),
          '目录路径已改变。')
    check(Path.cwd().resolve() == tree and session.trust(root) is True, '只能在任务工作树执行，且主项目须已受信任。')
    check(primary(root) == (kind, root), '主目录已改变。')
    folder = session.sessions_dir() / job['sid']
    current = os.environ.get('FREEHAND_SESSION')
    check(not current or Path(current).resolve() == folder.resolve(), '只能从任务对话或独立终端验收。')
    info = session.info(folder)
    check(info.get('cwd') == str(tree) and info.get('project') == str(root) and not info.get('archived')
          and info.get('worktree_task', job['id']) == job['id'], '任务会话已切换目录、移除或归档。')
    check(clean(root, kind) == job['base'], '主线提交或分支已变化，暂停合并以便重新集成和验收。')
    tip, branch, bookmark = clean(tree, kind)
    base = job['base'][0]
    check(tip != base and (bookmark or branch) == job['name'], '没有新提交或任务分支/书签已变化。')
    if kind == 'git':
        check(workbench.same_repository(root, tree), '不是同一 Git 仓库。')
        try:
            git(tree, 'merge-base', '--is-ancestor', base, tip)
            git(tree, 'diff', '--check', base, tip)
        except workbench.WorkbenchError:
            raise TaskError('任务提交无法快进或 git diff --check 未通过。') from None
    else:
        records = workbench.read_json(hgshares.registry(root))
        check(hgshares.verified(root, tree, records).get('managed') and branch == job['base'][1], 'Share 归属已变。')
        check(hg(root, 'log', '-r', f'ancestor(id("{base}"),id("{tip}"))', '-T', '{node}') == base,
              'Hg 提交不支持快进。')
    return tip


def ensure_idle(job: dict) -> None:
    for folder in session.sessions_dir().iterdir():
        if folder.name != job['sid'] and busy(folder):
            cwd = session.info(folder).get('cwd')
            if cwd and any(Path(cwd).resolve().is_relative_to(job[key]) for key in ('main', 'tree')):
                raise TaskError('另一个对话正在使用主目录或任务目录，请待空闲后重新验收。')


def finish(args: argparse.Namespace) -> None:
    job = read(args.task)
    check(job['merge'] is True and job['phase'] == 'started', '任务未授权合并、未确认启动或已完成。')
    check(args.test and Path(args.test[0]).name not in ('true', ':', 'echo', 'pwd', 'false'), '需要提供真实验收命令。')
    root = Path(job['main'])
    tip = validate(job)
    print('复验提交:', tip, file=sys.stderr, flush=True)
    check(subprocess.run(args.test, stdin=subprocess.DEVNULL).returncode == 0, '验收命令失败，未合并。')
    with lock(root), (hgshares.writing(root) if job['vcs'] == 'hg' else contextlib.nullcontext()):
        ensure_idle(job)
        check(read(args.task) == job and validate(job) == tip, '验收后版本变化，禁止合并。')
        job['tested'] = tip
        save(job, 'integration_pending')
        if job['vcs'] == 'git':
            git(root, 'merge', '--ff-only', '--no-overwrite-ignore', tip)
        else:
            hgflow.update(root, tip)
            # An update by node deactivates the parent bookmark. Only reattach an unchanged bookmark without force.
            mark = job['base'][2]
            if mark:
                current = hgflow.clean(root)
                bookmarks = {b['bookmark']: b['node'] for b in json.loads(hg(root, 'bookmarks', '-Tjson'))}
                check(current['node'] == tip and not current['bookmark'] and bookmarks.get(mark) == job['base'][0],
                      '主线书签已变化，工作目录已更新，请手动核对书签。')
                hg(root, 'bookmark', '--', mark)
        check(clean(root, job['vcs']) == [tip, *job['base'][1:]], '操作后主线校验不一致，请人工核实。')
        save(job, 'merged')
        report(job)
