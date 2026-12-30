"""Exercise the publication boundary with local Git objects only, never a real fork."""
import os
from pathlib import Path
import subprocess

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/homepage-tree.sh'
REMOTE = 'refs/remotes/fork/local-dev'


@pytest.fixture
def env(tmp_path):
    return dict(PATH=os.environ['PATH'], HOME=str(tmp_path), GIT_CONFIG_NOSYSTEM='1', GIT_ALLOW_PROTOCOL='file')


@pytest.fixture
def repo(tmp_path, env):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=tmp_path, env=env, text=True).strip()

    def prepare(page, base, *, reject=False):
        result = subprocess.run(['bash', SCRIPT, page, base], cwd=tmp_path, env=env, capture_output=True, text=True)
        if reject:
            assert result.returncode and not result.stdout
        else:
            assert not result.returncode, result.stderr
        return result.stdout.strip()

    git('init', '-q', '-b', 'project-skill-loading')
    git('config', 'user.name', 'Offline test')
    git('config', 'user.email', 'test@example.org')
    (tmp_path / 'README.md').write_text('original')
    git('add', 'README.md')
    git('commit', '-qm', 'base')
    base = git('rev-parse', 'HEAD')
    git('update-ref', REMOTE, base)
    (tmp_path / 'app.py').write_text('development')
    git('add', 'app.py')
    git('commit', '-qm', 'product')
    (tmp_path / 'README.md').write_text('reviewed')
    git('commit', '-qam', 'homepage')
    return git, prepare, base


def test_only_reviewed_delta_and_no_local_changes(repo, tmp_path):
    git, prepare, base = repo
    (tmp_path / 'README.md').write_text('staged')
    git('add', 'README.md')
    (tmp_path / 'README.md').write_text('uncommitted')
    before = git('show-ref'), git('write-tree')
    tree = prepare('HEAD', base)
    assert git('ls-tree', '--name-only', tree) == 'README.md'
    assert git('show', f'{tree}:README.md') == 'reviewed'
    assert (git('show-ref'), git('write-tree')) == before
    assert (tmp_path / 'README.md').read_text() == 'uncommitted'
    published = git('commit-tree', tree, '-p', base, '-m', 'published')
    git('update-ref', REMOTE, published)
    assert prepare('HEAD', published) == tree


def test_refuses_product_files_stale_base_and_overlapping_edits(repo, tmp_path):
    git, prepare, base = repo
    prepare('HEAD^', base, reject=True)
    (tmp_path / 'README.md').write_text('different edit')
    git('add', 'README.md')
    concurrent = git('commit-tree', git('write-tree'), '-p', base, '-m', 'concurrent')
    git('update-ref', REMOTE, concurrent)
    prepare('HEAD', base, reject=True)
    prepare('HEAD', concurrent, reject=True)


@pytest.mark.parametrize('name', ['feature/发布首页', 'sync/upstream-stability'])
def test_uses_the_checked_out_branch_in_a_linked_worktree(repo, tmp_path, env, name):
    git, _, base = repo
    checkout = tmp_path / 'different-folder-name'
    git('worktree', 'add', '-q', '-b', name, str(checkout), 'HEAD')
    ref = subprocess.check_output(['bash', SCRIPT.with_name('development-ref.sh')], cwd=checkout, env=env, text=True)
    assert ref.strip() == f'refs/heads/{name}'
    tree = subprocess.check_output(['bash', SCRIPT, 'HEAD', base], cwd=checkout, env=env, text=True).strip()
    assert git('ls-tree', '--name-only', tree) == 'README.md'
    assert git('show', f'{tree}:README.md') == 'reviewed'


@pytest.mark.parametrize('name', ['local-dev', 'main', 'pr/729-svg-preview', None])
def test_refuses_protected_branches_and_detached_head(repo, name):
    git, prepare, base = repo
    if name:
        git('branch', '-m', name)
    else:
        git('checkout', '-q', '--detach')
    prepare('HEAD', base, reject=True)
