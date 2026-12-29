"""GitHub skill libraries. Each project selects its own libraries and skills."""
from __future__ import annotations

from collections import Counter
import hashlib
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
from freehand.runtime import auth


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
            or not isinstance(data.get('projects'), dict) or not isinstance(data.get('disabled_skills', []), list)
            or not all(isinstance(name, str) for name in data.get('disabled_skills', []))):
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
    packages = {name[len(prefix):].split('/')[0] for name in files if name.startswith(prefix)
                and name.endswith('/SKILL.md') and name[len(prefix):].count('/') == 1}
    total = 0
    for name, entry in files.items():
        if not name.startswith(prefix):
            continue
        parts = name[len(prefix):].split('/')
        if parts[0] not in packages:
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


def _index(folder: Path, project: str) -> Path:
    return folder / f'INDEX-{hashlib.sha256(project.encode()).hexdigest()[:16]}.md'


def _skills(folder: Path, config: dict, *, include_disabled: bool = False):
    disabled = set() if include_disabled else set(config.get('disabled_skills', []))
    for skill in session.skills_in(folder / 'skills', 'network'):
        if skill['name'] not in disabled:
            yield skill


def _save(folder: Path, config: dict, changed: str | None = None) -> None:
    skills = list(session.skills_in(folder / 'skills', 'network'))
    if not skills:
        raise ValueError('No skills found. Choose a folder containing <skill>/SKILL.md.')
    global_disabled = set(config.get('disabled_skills', []))
    for project, selection in config['projects'].items():
        if changed and project != changed:
            continue
        if not selection['enabled']:
            _index(folder, project).unlink(missing_ok=True)
            continue
        disabled = global_disabled.union(selection['disabled_skills'])
        rows = [f"- {s['name']}: {s['description']} (skills/{Path(s['path']).parent.name}/SKILL.md)\n"
                for s in skills if s['name'] not in disabled and s['model_invocation']]
        tmp = folder / '.INDEX.tmp'
        tmp.write_text(''.join(rows), encoding='utf-8')
        tmp.replace(_index(folder, project))
    session._atomic_write_json(folder / 'config.json', config)


def _sync(folder: Path, config: dict, adding: bool) -> None:
    root = _root()
    root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temp:
        staged, old = Path(temp) / 'new', Path(temp) / 'old'
        _download(config['url'], staged / 'skills')
        with _LOCK:
            # A slow sync must not undo a concurrent edit, selection or removal.
            _save(staged, config if adding else _config(folder))
            if not adding:
                folder.rename(old)
            try:
                staged.rename(folder)
            except OSError:
                if not adding:
                    old.rename(folder)
                raise


def _libraries():
    for path in sorted(_root().glob('*/config.json')):
        yield path.parent, _config(path.parent)


def _list(project: str | None) -> list[dict]:
    result = []
    for folder, config in _libraries():
        selection = config['projects'].get(project, {}) if project else config
        disabled = set(selection.get('disabled_skills', []))
        skills = list(_skills(folder, config, include_disabled=not project))
        result.append(dict(id=folder.name, name=config['name'], description=config['description'], url=config['url'],
                           selected=selection.get('enabled', False), total=len(skills),
                           enabled=sum(s['name'] not in disabled for s in skills)))
    return sorted(result, key=lambda lib: lib['name'].casefold())


def manage(data: dict, project: str | None = None) -> dict:
    action = data.get('action')
    if action == 'add':
        url = str(data.get('url', '')).strip()
        _, _, repo = _source(url)
        config = dict(name=str(data.get('name', '')).strip() or repo, url=url,
                      description=str(data.get('description', '')).strip(), projects={})
        _sync(_library(uuid.uuid4().hex), config, True)
    elif action == 'update':
        folder = _library(data.get('id'))
        _sync(folder, _config(folder), False)
    if action == 'commands':
        return {'commands': [dict(name=c['name'], description=c['description']) for c in commands()]}
    with _LOCK:
        if action not in ('list', 'add', 'update'):
            folder = _library(data.get('id'))
            config = _config(folder)
            if action == 'remove':
                shutil.rmtree(folder)
            elif action == 'edit':
                config.update(name=str(data.get('name', '')).strip() or _source(config['url'])[2],
                              description=str(data.get('description', '')).strip())
                session._atomic_write_json(folder / 'config.json', config)
            elif action in ('select', 'skills') or (project and action == 'toggle'):
                selection = config
                if project:
                    selection = config['projects'].setdefault(project, dict(enabled=False, disabled_skills=[]))
                if action == 'skills':
                    disabled = set(selection.get('disabled_skills', []))
                    return {'skills': [dict(name=s['name'], description=s['description'],
                                            enabled=s['name'] not in disabled)
                                       for s in _skills(folder, config, include_disabled=not project)]}
                if action == 'toggle':
                    if not isinstance(data.get('enabled'), bool):
                        raise ValueError('Invalid library selection.')
                    selection['enabled'] = data['enabled']
                else:
                    disabled = data.get('disabled_skills')
                    if not isinstance(disabled, list) or not all(isinstance(s, str) for s in disabled):
                        raise ValueError('Invalid skill selection.')
                    if project:
                        # The project picker omits globally hidden rows. Keep their previous local state.
                        hidden = set(config.get('disabled_skills', []))
                        disabled = set(disabled) | hidden.intersection(selection['disabled_skills'])
                    selection['disabled_skills'] = sorted(disabled)
                _save(folder, config, project)
            else:
                raise ValueError('Unknown library action or missing project.')
        return {'libraries': _list(project)}


def commands() -> list[dict]:
    """Only qualify ambiguous names. A display name need not itself be a valid command segment."""
    with _LOCK:
        items = []
        for folder, config in _libraries():
            library = config['name']
            prefix = re.sub('[^a-zA-Z0-9_-]+', '-', library).strip('-') or folder.name[:8]
            for skill in _skills(folder, config):
                name = skill['name'].lower()
                if re.fullmatch('[a-z0-9][a-z0-9_-]*', name):
                    items.append((name, prefix, folder.name, skill, library))
    counts = Counter(name for name, *_ in items)
    qualified = Counter((prefix.lower(), name) for name, prefix, *_ in items)
    result = []
    for name, prefix, key, skill, library in items:
        if qualified[prefix.lower(), name] > 1:
            prefix += '-' + key[:8]
        token = f'{prefix}/{name}' if counts[name] > 1 else name
        result.append(dict(name=token, kind='skill', path=skill['path'],
                           description=f"[{library}] {skill['description']}"[:200]))
    return sorted(result, key=lambda c: c['name'].lower())


def indexes(project: str | None) -> list[dict]:
    if not project:
        return []
    with _LOCK:
        result = []
        for folder, config in _libraries():
            if not config['projects'].get(project, {}).get('enabled'):
                continue
            index = _index(folder, project)
            if index.stat().st_size:
                result.append(dict(name=config['name'], description=config['description'], index=str(index)))
        return result
