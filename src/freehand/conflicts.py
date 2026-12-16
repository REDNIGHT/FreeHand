"""Review ordinary text conflicts. Keep deletes, renames and binary resolutions in the native VCS."""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
from pathlib import Path

from freehand.vcs import hg
from freehand.workbench import git, inside, require


LIMIT = 200_000
UNSUPPORTED = 'Use the native editor for binary, large, deleted, renamed or non-UTF-8 files.'
STALE = 'The conflict or working file changed. Reopen it before saving.'


def unresolved(root: Path, mercurial: bool) -> dict:
    if mercurial:
        entries = json.loads(hg(root, 'resolve', '--list', '-Tjson'))
        return {e['path']: {} for e in entries if e['mergestatus'] == 'U'}
    files = {}
    for line in git(root, 'ls-files', '-u', '-z').split('\0'):
        if not line:
            continue
        metadata, _, path = line.partition('\t')
        mode, blob, index = metadata.split()
        files.setdefault(path, {})[index] = (mode, blob)
    return files


def checked(text: str) -> str:
    require(isinstance(text, str) and '\ufffd' not in text and '\x00' not in text
            and len(text.encode('utf-8')) <= LIMIT, UNSUPPORTED)
    return text


def review(root: Path, mercurial: bool, path: str) -> dict:
    entries = unresolved(root, mercurial)
    require(isinstance(path, str) and path in entries, STALE, 409)
    file = inside(root, path, exists=False)
    require(file == root / path and file.is_file() and file.stat().st_size <= LIMIT
            and not any(p.casefold() in ('.hg', '.git') for p in Path(path).parts), UNSUPPORTED)
    raw = file.read_bytes()
    current = checked(raw.decode('utf-8', errors='replace'))
    if mercurial:
        parents = hg(root, 'log', '-r', 'wdir()', '-T', '{p1node} {p2node}').split()
        require(len(parents) == 2 and '0' * 40 not in parents, UNSUPPORTED)
        revs = [*parents, f'ancestor(id("{parents[0]}"),id("{parents[1]}"))']
        sides = [checked(hg(root, 'cat', '-r', rev, '--', 'path:' + path)) for rev in revs]
    else:
        stages = entries[path]
        require(stages.keys() == {'1', '2', '3'} and all(m in ('100644', '100755') for m, _ in stages.values()),
                UNSUPPORTED)
        revs = [stages[s][1] for s in ('2', '3', '1')]
        sides = [checked(git(root, 'cat-file', 'blob', blob)) for blob in revs]
    key = hashlib.sha256(json.dumps([str(root), path, revs, sides]).encode() + raw).hexdigest()
    return dict(local=sides[0], other=sides[1], base=sides[2], working=current, key=key)


def resolve(root: Path, mercurial: bool, data: dict) -> dict:
    require(data.get('confirm') is True, 'Confirm the reviewed file.')
    path = data.get('path')
    result = checked(data.get('text'))
    require(not re.search(r'^(?:<{7}|>{7}|\|{7})(?: |$)', result, re.MULTILINE), 'Remove conflict markers first.')
    old = review(root, mercurial, path)
    require(old['key'] == data.get('key'), STALE, 409)
    file = root / path
    # Browser textareas normalize newlines. Retain the working copy's convention and executable bit.
    if '\r\n' in old['working']:
        result = result.replace('\r\n', '\n').replace('\n', '\r\n')
    with tempfile.NamedTemporaryFile(dir=file.parent, delete=False) as tmp:
        tmp.write(result.encode())
    try:
        require(file.resolve() == file and file.read_bytes() == old['working'].encode(), STALE, 409)
        os.chmod(tmp.name, stat.S_IMODE(file.stat().st_mode) & 0o777)
        os.replace(tmp.name, file)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    if mercurial:
        hg(root, 'resolve', '--mark', '--', 'path:' + path)
    else:
        git(root, 'add', '--', path)
    return {'ok': True}
