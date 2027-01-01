"""Explicit Mercurial synchronization. Do not load executable repository configuration."""
from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from freehand import session
from freehand.vcs import HgError, hg, hg_root
from freehand.workbench import require


NAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,63}')


def destination(value: str) -> bool:
    if not value or any(ord(c) < 32 for c in value) or any(c in value for c in '$?#'):
        return False
    if Path(value).is_absolute():
        return True
    try:
        url = urlsplit(value)
        return bool(url.scheme in ('https', 'ssh') and url.hostname and not url.hostname.startswith('-')
                    and url.password is None and (url.username is None or url.scheme == 'ssh')
                    and not re.search(r'\s', value))
    except ValueError:
        return False


def config(root: Path) -> tuple[Path, str, dict]:
    # Parse just literal repository aliases. Never evaluate includes, hooks, extensions or path substitutions.
    path = root / '.hg/hgrc'
    require(path.resolve() == path and (not path.exists() or (path.is_file() and path.stat().st_size < 1_000_000)),
            'Cannot safely edit this repository configuration.')
    source = path.read_bytes().decode('utf-8') if path.exists() else ''
    entries = {}
    section = False
    for i, line in enumerate(source.splitlines()):
        if line.startswith('['):
            section = line.strip() == '[paths]'
        elif section and line.strip() and not line.startswith(('#', ';')):
            name, _, value = line.partition('=')
            name = name.rstrip()
            require(NAME.fullmatch(name) and name not in entries, 'Edit compound path definitions in Mercurial.')
            entries[name] = (i, value.strip())
    return path, source, entries


def remote_root(root: Path, main: Path) -> Path:
    # A private [paths] list shadows the shared list, even when its entries cannot be used safely.
    if root != main and config(root)[2]:
        require(session.trust(root) is True, 'Trust this Share before using its remote paths.', 403)
        return root
    return main


def paths(root: Path) -> list:
    require(session.trust(root) is True, 'Manage remotes from a trusted repository.', 403)
    return [{'name': name, 'url': value} for name, (_, value) in config(root)[2].items() if destination(value)]


def edit(root: Path, name: str, url: str, adding: bool, *, previous: str | None = None) -> None:
    path, old, entries = config(root)
    if adding:
        require(name not in entries, 'This alias already exists.')
        new = old + ('' if not old or old.endswith('\n') else '\n') + f'[paths]\n{name} = {url}\n'
    else:
        require(name in entries and entries[name][1] == (previous or url),
                'The remote changed. Refresh the panel.', 409)
        lines = old.splitlines(keepends=True)
        index = entries[name][0]
        if previous is None:
            del lines[index]
        else:
            require(isinstance(url, str) and len(url) < 2048 and destination(url), 'Invalid Mercurial path.')
            lines[index] = f'{name} = {url}\n'
        new = ''.join(lines)
    # Keep unrelated settings byte-for-byte and avoid overwriting a concurrent edit.
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(new.encode())
    try:
        require(config(root)[1] == old, 'Configuration changed. Try again.', 409)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def _known_heads(root: Path, branch: str, url: str) -> list[str]:
    # Incoming omits heads already downloaded (including by another Share). Outgoing omits secret changesets.
    name = json.dumps('literal:' + branch, ensure_ascii=False)
    remote = json.dumps(url, ensure_ascii=False)
    query = f'heads(ancestors(branch({name}) - outgoing({remote}) - secret()))'
    return hg(root, 'log', '-r', query, '-T', '{node}\n').splitlines()


def _transfer(root: Path, action: str, revisions: list[str], url: str) -> None:
    # Even push -r advances matching bookmarks. Exchange only through an empty, private bookmark namespace.
    with tempfile.TemporaryDirectory(prefix='freehand-transfer-') as folder:
        scratch = Path(folder) / 'repo'
        hg(root, '--config', 'extensions.share=', 'share', '-U', '--', str(root), str(scratch))
        require('bookmarksinstore' not in hg(scratch, 'debugrequires').splitlines(),
                'Unsupported Mercurial store.')
        hg(scratch, action, *revisions, '--', url)


def operate(root: Path, data: dict, *, revision: str | None = None,
            branch: str | None = None, check_branch: str | None = None) -> dict:
    action, name, url = data['action'], data.get('name'), data.get('url')
    require(session.trust(root) is True, 'Use the trusted main repository for remote operations.', 403)
    require(data.get('confirm') is True and isinstance(name, str) and NAME.fullmatch(name),
            'Confirm the Mercurial path name and operation.')
    require(isinstance(url, str) and len(url) < 2048 and url == url.strip() and destination(url),
            'Use HTTPS, SSH or a trusted local repository. No passwords, query strings or fragments.')
    if action in ('remote-add', 'remote-remove'):
        edit(root, name, url, action == 'remote-add')
        return {'ok': True}
    require({'name': name, 'url': url} in paths(root), 'Remote changed. Refresh first.', 409)
    if Path(url).is_absolute():
        target = Path(url)
        require(hg_root(target) == target and session.trust(target) is True,
                'Open and trust this local repository first.', 403)
    direction = 'incoming' if action in ('incoming', 'pull') else 'outgoing'
    try:
        scope = ['-r', revision] if revision else []
        template = '{dict(node,branch,desc)|json}\n'
        if branch:
            scope = ['-b', branch]
            template = '{dict(node,branch)|json}\n'
        elif check_branch:
            template = '{dict(branch)|json}\n'
        raw = hg(root, direction, *scope, '-q', '-T', template, '--', url, allowed=(0, 1))
        rows = [json.loads(line) for line in raw.splitlines() if line.strip()]
        if check_branch:
            return {'total': sum(r['branch'] == check_branch for r in rows)}
        known = _known_heads(root, branch, url) if branch else []
        digest = hashlib.sha256(json.dumps([direction, url, raw, known]).encode()).hexdigest()
        if action != direction:
            require((rows or known) and data.get('preview') == digest,
                    'Review the latest changesets before syncing.', 409)
        if branch and not rows:
            return {'heads': known, 'total': 0, 'preview': digest}
        if action == direction:
            return {'changesets': rows[:100], 'total': len(rows), 'preview': digest}
        # Pin the exact reviewed set, even if a new head appears after the preview. Never update or force.
        require(len(rows) <= 1000 and all(re.fullmatch('[0-9a-f]{40}', r['node']) for r in rows),
                'Use the Mercurial CLI for a large synchronization.')
        revisions = [arg for r in rows for arg in ('-r', r['node'])]
        _transfer(root, action, revisions, url)
        if branch:
            # Reduce the reviewed union, not all local heads. Ancestors can cross other named branches.
            nodes = known + [r['node'] for r in rows if r['branch'] == branch]
            refs = ' or '.join(f'id("{node}")' for node in nodes)
            heads = hg(root, 'log', '-r', f'heads(ancestors({refs}))', '-T', '{node}\n').splitlines()
            return {'total': len(rows), 'heads': heads}
        return {'total': len(rows)}
    except (HgError, json.JSONDecodeError):
        # Remote diagnostics may contain credentials supplied by a configured auth helper.
        raise HgError('Mercurial synchronization failed. Check connectivity, access and repository heads.') from None
