"""The unattended worker's command boundary. No model-supplied text is evaluated by a shell."""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import shlex
import sys
import tempfile
from pathlib import Path

from .files import DENIED, Files


def sandbox(root, ledger, writable):
    # The same command policy runs on other POSIX hosts. On macOS enforce the directory boundary twice.
    if sys.platform != 'darwin':
        return
    policy = b'''(version 1)(deny default)
        (allow file-read-metadata)
        (allow file-read-data (subpath (param "ROOT")))
        (allow file-read-data file-write-data (literal (param "LEDGER")))'''
    if writable:
        policy += b'(allow file-write* (subpath (param "ROOT")))'
    params = (ctypes.c_char_p * 5)(b'ROOT', os.fsencode(root), b'LEDGER', os.fsencode(ledger), None)
    error = ctypes.c_char_p()
    lib = ctypes.CDLL('/usr/lib/libsandbox.dylib')
    if lib.sandbox_init_with_parameters(policy, 0, params, ctypes.byref(error)) != 0:
        raise PermissionError


def execute():
    """Run in a fresh process for each command. Retain only the fingerprints needed for write conflicts."""
    try:
        ledger = Path(os.environ['WAKE_LEDGER'])
        writable = os.environ['WAKE_ACCESS'] == 'write'
        root = Path.cwd()
        if os.environ['WAKE_ROOT'] != str(root):
            raise PermissionError
        sandbox(root, ledger, writable)
        files = Files(root, writable)
        files.seen = {Path(k): bytes.fromhex(v) for k, v in json.loads(ledger.read_text()).items()}
        output = files.execute(os.environ['WAKE_COMMAND'])
        ledger.write_text(json.dumps({str(k): v.hex() for k, v in files.seen.items()}))
        print(output[:30000])
        return 0
    except (FileNotFoundError, NotADirectoryError, IsADirectoryError) as error:
        print(error.strerror)
        return 1
    except (KeyError, ValueError, OSError):
        print('Denied. ' + DENIED + ' Read existing files before replacing them.')
        return 77


@contextlib.contextmanager
def command_path(home, spec):
    """Only in the disposable turn worker, never the Web server. No system shell fallback on PATH."""
    with tempfile.TemporaryDirectory(dir=home, prefix='.wake-') as tmp:
        folder = Path(tmp).resolve()
        ledger = folder / 'seen.json'
        ledger.write_text('{}')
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
