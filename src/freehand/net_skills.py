"""GitHub skill libraries and their local cache."""
from __future__ import annotations

from collections import Counter
import json
from pathlib import Path
import re
import shutil
import tempfile
import threading
from urllib.request import urlopen
import uuid
import zipfile

from freehand import session
from freehand.runtime import auth, osutil


_LOCK = threading.RLock()
_GITHUB = re.compile(r'https://github\.com/([\w.-]+)/([\w.-]+)(?:/tree/([\w.-]+)(?:/(.+))?)?')


def _root() -> Path:
    return auth.home() / 'net-skills'


def _library(key: str) -> Path:
    if not isinstance(key, str) or not re.fullmatch('[0-9a-f]{32}', key):
        raise ValueError('Invalid library ID.')
    return _root() / key


def _config(folder: Path) -> dict:
    path = folder / 'config.json'
    data = json.loads(path.read_text(encoding='utf-8'))
    if (not isinstance(data, dict) or not all(isinstance(data.get(k), str) for k in ('name', 'url', 'description'))
            or not isinstance(data.get('enabled', True), bool)):
        raise session.SettingsError(f'Invalid library settings: {path}')
    return data


def _source(url: str) -> tuple[str, str, str]:
    match = _GITHUB.fullmatch(url.rstrip('/'))
    if not match:
        raise ValueError('Enter a public GitHub repository or /tree/branch/folder URL.')
    owner, repo, ref, directory = match.groups()
    repo = repo.removesuffix('.git')
    if any(p in ('', '.', '..') for p in (owner, repo, ref or 'HEAD')):
        raise ValueError('Invalid GitHub URL.')
    return f'https://codeload.github.com/{owner}/{repo}/zip/{ref or "HEAD"}', directory or '', repo


def _extract(archive: zipfile.ZipFile, directory: str, target: Path) -> None:
    # GitHub wraps the tree in a single repository directory. Never extract the rest of the repository.
    files = {f.filename.partition('/')[2]: f for f in archive.infolist() if not f.is_dir()}
    prefix = directory + '/' if directory else ''
    if not prefix and any(name.startswith('skills/') for name in files):
        prefix = 'skills/'
    total = 0
    for name, entry in files.items():
        if not name.startswith(prefix):
            continue
        parts = name[len(prefix):].split('/')
        if f'{prefix}{parts[0]}/SKILL.md' not in files:
            continue
        if any(p in ('', '.', '..') or '\\' in p or ':' in p for p in parts):
            raise ValueError('Invalid skill archive path.')
        total += entry.file_size
        if total > 512 * 1024 * 1024:
            raise ValueError('Skills exceed 512 MiB.')
        dest = target.joinpath(*parts)
        dest.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(entry) as source, dest.open('xb') as output:
            shutil.copyfileobj(source, output)
        if entry.external_attr >> 16 & 0o111:
            dest.chmod(0o755)


def _download(url: str, target: Path) -> None:
    address, directory, _ = _source(url)
    with tempfile.TemporaryFile() as tmp:
        with urlopen(address, timeout=60) as response:
            while chunk := response.read(1024 * 1024):
                tmp.write(chunk)
                if tmp.tell() > 512 * 1024 * 1024:
                    raise ValueError('GitHub archive exceeds 512 MiB.')
        try:
            with zipfile.ZipFile(tmp) as archive:
                _extract(archive, directory, target)
        except zipfile.BadZipFile as exc:
            raise ValueError('Invalid GitHub archive.') from exc


def _sync(folder: Path, config: dict, adding: bool) -> None:
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temp:
        staged, old = Path(temp) / 'new', Path(temp) / 'old'
        _download(config['url'], staged / 'skills')
        if not any(session.skills_in(staged / 'skills', 'network')):
            raise ValueError('No skills found. Choose a folder containing <skill>/SKILL.md.')
        with _LOCK:
            # A slow sync must not undo a concurrent edit or removal.
            session._atomic_write_json(staged / 'config.json', config if adding else _config(folder))
            if not adding:
                folder.rename(old)
            try:
                staged.rename(folder)
            except OSError:
                if not adding:
                    old.rename(folder)
                raise


def _libraries(errors: list[dict] | None = None):
    for path in sorted(_root().glob('*/config.json')):
        try:
            config = _config(path.parent)
        except (OSError, ValueError) as exc:
            if errors is not None:
                errors.append(dict(id=path.parent.name, error=str(exc)))
            continue
        yield path.parent, config


def _list() -> dict:
    result, errors = [], []
    for folder, config in _libraries(errors):
        total = sum(1 for _ in session.skills_in(folder / 'skills', 'network'))
        result.append(dict(id=folder.name, name=config['name'], description=config['description'], url=config['url'],
                           total=total, enabled=config.get('enabled', True)))
    return {'libraries': sorted(result, key=lambda lib: lib['name'].casefold()), 'errors': errors}


def _change_library(action: str, data: dict) -> None:
    folder = _library(data.get('id'))
    config = _config(folder)
    if action == 'remove':
        shutil.rmtree(folder)
        return
    if action == 'activate':
        if not isinstance(data.get('enabled'), bool):
            raise ValueError('Invalid library activation state.')
        config['enabled'] = data['enabled']
    elif action == 'edit':
        config.update(name=str(data.get('name', '')).strip() or _source(config['url'])[2],
                      description=str(data.get('description', '')).strip())
    else:
        raise ValueError('Unknown library action.')
    session._atomic_write_json(folder / 'config.json', config)


def manage(data: dict) -> dict:
    action = data.get('action')
    if action == 'commands':
        return {'commands': [dict(name=c['name'], description=c['description']) for c in commands()]}
    if action == 'add':
        url = str(data.get('url', '')).strip()
        _, _, repo = _source(url)
        config = dict(name=str(data.get('name', '')).strip() or repo, url=url,
                      description=str(data.get('description', '')).strip(), enabled=True)
        _sync(_library(uuid.uuid4().hex), config, True)
    elif action == 'update':
        folder = _library(data.get('id'))
        # The cache folder itself is swapped at publication. Serialize downloads on a stable sibling instead.
        with folder.with_suffix('.lock').open('a+') as lock:
            osutil.lock(lock)
            _sync(folder, _config(folder), False)
    with _LOCK:
        if action not in ('list', 'add', 'update'):
            _change_library(action, data)
        return _list()


def commands(*, for_model: bool = False) -> list[dict]:
    """Only qualify ambiguous names. A display name need not itself be a valid command segment."""
    with _LOCK:
        items = []
        for folder, config in _libraries():
            if not config.get('enabled', True):
                continue
            library = config['name']
            prefix = re.sub('[^a-zA-Z0-9_-]+', '-', library).strip('-') or folder.name[:8]
            for skill in session.skills_in(folder / 'skills', 'network'):
                name = skill['name'].lower()
                if re.fullmatch('[a-z0-9][a-z0-9_-]*', name):
                    items.append((name, prefix, folder.name, skill, library))
    counts = Counter(name for name, *_ in items)
    qualified = Counter((prefix.lower(), name) for name, prefix, *_ in items)
    packages = Counter((key, name) for name, _, key, *_ in items)
    result = []
    for name, prefix, key, skill, library in items:
        # Resolve collisions before filtering so references keep the same names as the composer.
        if for_model and not skill['model_invocation']:
            continue
        if qualified[prefix.lower(), name] > 1:
            prefix += '-' + key[:8]
        if packages[key, name] > 1:
            # Keep the package identity stable across updates and case-insensitive command lookup.
            leaf = Path(skill['path']).parent.name
            prefix += '-' + (leaf if re.fullmatch('[a-z0-9][a-z0-9_-]*', leaf) else '_' + leaf.encode().hex())
        token = f'{prefix}/{name}' if counts[name] > 1 else name
        result.append(dict(name=token, kind='skill', path=skill['path'],
                           description=f"[{library}] {skill['description']}"[:200]))
    return sorted(result, key=lambda c: c['name'].lower())
