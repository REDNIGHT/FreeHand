"""Run Bash only inside a disposable, networkless macOS sandbox. The real working tree is not mounted."""
from __future__ import annotations

import contextlib
import json
import os
import resource
import shlex
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

from .files import Files


POLICY = '''(version 1)
(deny default)
(allow process-fork process-exec sysctl-read)
(allow file-read* (literal "/") (subpath "/bin") (subpath "/usr/bin") (subpath "/usr/lib")
    (subpath "/usr/share") (subpath "/System/Library") (subpath "/Library/Developer/CommandLineTools/usr")
    (subpath (param "PYBIN")) (subpath (param "PYLIB")) (subpath (param "WORK")) (subpath (param "INDEX")))
(allow file-read* file-write* (literal "/dev/null") (literal "/dev/urandom") (subpath (param "TEMP")))
'''
GIT = '/Library/Developer/CommandLineTools/usr/bin'


def git_baseline(env, work):
    # Only a detached baseline of the visible files. Never execute Git against the real repo or its config.
    git = GIT + '/git'
    if not Path(git).exists() or Path(env['GIT_DIR']).exists():
        return
    init = dict(env, GIT_AUTHOR_NAME='Scheduler', GIT_AUTHOR_EMAIL='scheduler@localhost',
                GIT_COMMITTER_NAME='Scheduler', GIT_COMMITTER_EMAIL='scheduler@localhost')
    for args in (['init', '-q', '--template='], ['add', '-A'], ['commit', '-qm', 'Wake snapshot', '--allow-empty']):
        subprocess.run([git, *args], cwd=work, env=init, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True, timeout=15)


def shell(command, folder, work, writable):
    tmp = work.parent / 'tmp'
    tmp.mkdir()
    index = folder / 'index'
    # Only the interpreter and its libraries, never the invoking user's site packages or shell startup files.
    prefix = Path(sys.base_prefix).resolve()
    binary = prefix / 'bin'
    library = prefix / 'lib'
    env = dict(PATH=f'{binary}:{GIT}:/usr/bin:/bin', HOME=str(tmp), TMPDIR=str(tmp), LC_ALL='C',
               PYTHONDONTWRITEBYTECODE='1', PYTHONNOUSERSITE='1', GIT_CONFIG_NOSYSTEM='1', GIT_ATTR_NOSYSTEM='1',
               GIT_CONFIG_GLOBAL='/dev/null', GIT_DIR=str(index), GIT_WORK_TREE=str(work), GIT_OPTIONAL_LOCKS='0')
    git_baseline(env, work)
    policy = POLICY + ('(allow file-write* (subpath (param "WORK")))' if writable else '')
    args = ['/usr/bin/sandbox-exec', '-D', f'PYBIN={binary}', '-D', f'PYLIB={library}', '-D', f'INDEX={index}',
            '-D', f'WORK={work}', '-D', f'TEMP={tmp}']
    # Git resolves each ancestor. Grant stat on these exact directories, not listing or reading sibling files.
    for i, ancestor in enumerate(work.parents):
        args.extend(['-D', f'P{i}={ancestor}'])
        policy += f'(allow file-read-metadata (literal (param "P{i}")))'
    args += ['-p', policy, '/bin/bash', '--noprofile', '--norc', '-c', command]
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_FSIZE, (8 * 1024 * 1024,) * 2)
    resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    with tempfile.TemporaryFile(dir=folder) as output:
        code = subprocess.call(args, cwd=work, env=env, stdout=output, stderr=subprocess.STDOUT,
                               stdin=subprocess.DEVNULL)
        # The native tool starts this shim as a new session leader. Stop outstanding jobs before reading edits.
        if os.getsid(0) == os.getpid():
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            os.killpg(os.getpid(), signal.SIGTERM)
        output.seek(0)
        text = output.read(8 * 1024 * 1024)
        sys.stdout.buffer.write(text)
    denied = (b'Operation not permitted', b'Permission denied', b'sandbox-exec:')
    if code < 0 or code and any(s in text for s in denied):
        raise PermissionError
    return code


def execute():
    try:
        ledger = Path(os.environ['WAKE_LEDGER'])
        root = Path.cwd()
        if sys.platform != 'darwin' or os.environ['WAKE_ROOT'] != str(root):
            raise PermissionError
        files = Files(root, os.environ['WAKE_ACCESS'] == 'write')
        with tempfile.TemporaryDirectory(dir=ledger.parent) as job:
            work = Path(job) / 'project'
            before = files.snapshot(work)
            if not ledger.exists():
                ledger.write_text(json.dumps({str(k): v.hex() for k, v in before.items()}))
            code = shell(os.environ['WAKE_COMMAND'], ledger.parent, work, files.writable)
            if not code and files.writable:
                files.seen = {Path(k): bytes.fromhex(v) for k, v in json.loads(ledger.read_text()).items()}
                files.apply(Files(work, False), before)
                ledger.write_text(json.dumps({str(k): v.hex() for k, v in files.seen.items()}))
            return code
    except (KeyError, ValueError, OSError, subprocess.SubprocessError):
        print('Denied: sandbox unavailable, unsafe path, unsupported edit or concurrent change.')
        return 77


@contextlib.contextmanager
def command_path(home, spec):
    """Only in the disposable turn worker, never the Web server. No system shell fallback on PATH."""
    with tempfile.TemporaryDirectory(dir=home, prefix='.wake-') as tmp:
        folder = Path(tmp).resolve()
        ledger = folder / 'seen.json'
        if getattr(sys, 'frozen', False):
            args = [sys.executable, '_schedule', 'files']
        else:
            args = [sys.executable, '-I', '-S', '-B', '-c',
                    'import sys; sys.path.insert(0,sys.argv[1]); from freehand.scheduler.commands import execute; '
                    'sys.exit(execute())', str(Path(__file__).resolve().parents[2])]
        # The native interface selects bash by PATH. This executable forwards argv as data, not shell source.
        shim = folder / 'bash'
        shim.write_text('#!/bin/sh\n[ "$#" = 2 ] && [ "$1" = -lc ] || exit 1\n'
                        'export WAKE_COMMAND="$2"\nexec ' + shlex.join(args) + '\n')
        shim.chmod(0o700)
        if Path('/usr/bin/git').exists():
            (folder / 'git').symlink_to('/usr/bin/git')  # native undo snapshots, never a tool command
        prior = os.environ.get('PATH')
        os.environ['PATH'] = str(folder)
        try:
            yield {'inherit': 'none', 'set': {'PATH': str(folder), 'WAKE_LEDGER': str(ledger),
                                              'WAKE_ROOT': spec['project'], 'WAKE_ACCESS': spec['access']}}
        finally:
            if prior is None:
                os.environ.pop('PATH', None)
            else:
                os.environ['PATH'] = prior
