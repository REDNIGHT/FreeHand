"""Disposable repositories only: cover both merge directions without contacting GitHub."""
import importlib.util
import os
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/preview.py'
spec = importlib.util.spec_from_file_location('sync_preview', SCRIPT)
preview = importlib.util.module_from_spec(spec)
spec.loader.exec_module(preview)


def git(repo, *args):
    return subprocess.check_output(['git', *args], cwd=repo, text=True).strip()


def commit(repo, name, contents):
    (repo / name).write_text(contents, encoding='utf-8')
    git(repo, 'add', '--', name)
    git(repo, 'commit', '-qm', contents)
    return git(repo, 'rev-parse', 'HEAD')


@pytest.fixture
def repo(tmp_path, monkeypatch):
    # Never inherit an index or a checkout from the caller, even inside a Git hook.
    for key in list(os.environ):
        if key.startswith('GIT_'):
            monkeypatch.delenv(key)
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    monkeypatch.setenv('GIT_ALLOW_PROTOCOL', 'file')
    for role in ('AUTHOR', 'COMMITTER'):
        monkeypatch.setenv(f'GIT_{role}_NAME', 'Offline test')
        monkeypatch.setenv(f'GIT_{role}_EMAIL', 'test@example.org')
    local = tmp_path / 'local'
    upstream = tmp_path / 'official'
    git(tmp_path, 'init', '-q', '-b', 'sync/test', str(local))
    commit(local, 'shared.txt', 'base')
    git(local, 'branch', 'local-dev')
    git(local, 'clone', '-q', '--no-local', '.', str(upstream))
    git(upstream, 'branch', '-m', 'main')
    monkeypatch.setattr(preview, 'OFFICIAL', str(upstream))
    monkeypatch.chdir(local)
    return local, upstream


def test_official_conflict_leaves_no_objects_and_keeps_index_and_draft(repo, capsys):
    local, upstream = repo
    base = git(local, 'rev-parse', 'HEAD')
    incoming = commit(upstream, 'shared.txt', 'upstream change')
    commit(local, 'shared.txt', 'local change')
    (local / 'draft').write_text('staged')
    git(local, 'add', 'draft')
    (local / 'draft').write_text('unsaved')

    def snapshot():
        dot = local / '.git'
        return (git(local, 'show-ref'), (dot / 'index').read_bytes(), set((dot / 'objects').rglob('*')))

    original = snapshot()
    preview.preview('upstream')
    output = capsys.readouterr().out
    assert base in output and incoming in output and '需人工解决： shared.txt' in output
    assert '工作区不干净' in output and snapshot() == original
    assert not (local / '.git/FETCH_HEAD').exists()
    assert git(local, 'show', ':draft') == 'staged' and (local / 'draft').read_text() == 'unsaved'


def test_direction_and_fast_forward(repo, capsys):
    local, upstream = repo
    commit(local, 'custom.txt', 'custom feature')
    before = git(local, 'show-ref')
    preview.preview('upstream')
    assert '无需合并' in capsys.readouterr().out
    preview.preview('return')
    output = capsys.readouterr().out
    assert '可快进' in output and git(local, 'rev-parse', 'HEAD^{tree}') in output
    commit(upstream, 'other.txt', 'parallel change')
    preview.preview('upstream')
    assert '非快进，无文本冲突' in capsys.readouterr().out
    assert git(local, 'show-ref') == before


def test_return_reports_divergent_mainline(repo, capsys):
    local, upstream = repo
    commit(upstream, 'shared.txt', 'parallel change')
    git(local, 'fetch', '-q', str(upstream), 'main:refs/heads/local-dev')
    commit(local, 'shared.txt', 'local change')
    before = git(local, 'show-ref')
    preview.preview('return')
    assert '需人工解决： shared.txt' in capsys.readouterr().out
    assert git(local, 'show-ref') == before


@pytest.mark.parametrize('name', ['main', 'local-dev', 'pr/example'])
def test_refuses_protected_branch(repo, name):
    local, _ = repo
    git(local, 'symbolic-ref', 'HEAD', f'refs/heads/{name}')
    if name != 'local-dev':
        git(local, 'update-ref', 'HEAD', 'local-dev')
    with pytest.raises(SystemExit, match='开发分支'):
        preview.preview('return')


def test_refuses_redirected_source(repo):
    local, upstream = repo
    git(local, 'config', 'url.other.insteadOf', str(upstream))
    with pytest.raises(SystemExit, match='URL'):
        preview.preview('upstream')


def test_refuses_detached_head(repo):
    local, _ = repo
    git(local, 'update-ref', '--no-deref', 'HEAD', git(local, 'rev-parse', 'HEAD'))
    with pytest.raises(SystemExit):
        preview.preview('return')
