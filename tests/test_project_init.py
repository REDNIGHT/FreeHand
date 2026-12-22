"""Repository initialization is a project action, never a side effect of a conversation."""
import json
import shutil

import pytest

from freehand import hgflow, session
from freehand.vcs import hg
from test_workbench import client as project, get, git, post

client = project


@pytest.fixture
def setup_repo(client, tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path))
    monkeypatch.setenv('HGRCPATH', '')
    monkeypatch.setenv('HGUSER', 'Tester <test@example.org>')
    (tmp_path / '.gitconfig').write_text('[init]\n defaultBranch = development\n'
                                        '[user]\n name = Tester\n email = test@example.org\n')
    folder = client.hub.cwd
    (folder / 'notes.txt').write_text('existing project file')
    return folder


def draft(client):
    code, data = get(client, 'checkout-picker', folder=client.hub.cwd, picker='draft')
    assert code == 200, data
    return data


def options(client, vcs='git'):
    return dict(folder=str(client.hub.cwd), identity=draft(client)['init']['identity'], vcs=vcs,
                branch='trunk', empty=False, confirm=True)


@pytest.mark.parametrize('vcs,empty', [('git', False), ('git', True), ('hg', False), ('hg', True)])
def test_initialize_empty_project(client, setup_repo, vcs, empty):
    if not shutil.which(vcs):
        pytest.skip(f'{vcs} unavailable')
    folder = setup_repo
    init = draft(client)['init']
    if vcs == 'git':
        assert init['tools']['git'] == 'development'
    assert [p.name for p in folder.iterdir()] == ['notes.txt']
    data = options(client, vcs) | {'empty': empty, 'bookmark': 'review' if empty and vcs == 'hg' else ''}
    code, result = post(client, 'project-init', **data)
    assert code == 200, result
    assert not client.hub.controllers
    assert (folder / 'notes.txt').read_text() == 'existing project file'
    assert {f.name for f in folder.iterdir()} == {'.' + vcs, 'notes.txt'}
    if vcs == 'git':
        assert git(folder, 'branch', '--show-current').strip() == 'trunk'
        assert git(folder, 'status', '--porcelain').strip() == '?? notes.txt'
        assert git(folder, 'rev-list', '--all', '--count').strip() == str(int(empty))
        if empty:
            assert not git(folder, 'ls-tree', '-r', 'HEAD')
    else:
        here = hgflow.current(folder)
        assert here['branch'] == 'trunk' and here['bookmark'] == data['bookmark']
        assert here['rev'] == (0 if empty else -1)
        assert hg(folder, 'status').strip() == '? notes.txt'
        if empty:
            assert not json.loads(hg(folder, 'manifest', '-Tjson'))
    current = draft(client)
    assert current['repo'] and 'init' not in current
    row = current['worktrees'][0]
    if vcs == 'hg':
        assert 'branch' not in row
        code, row = get(client, 'checkout-picker', folder=folder, picker='hg-refs', root=current['root'],
                        path=row['path'], identity=row['identity'])
        assert code == 200
    assert row['branch'] == 'trunk'
    assert post(client, 'project-init', **data)[0] == 409


@pytest.mark.parametrize('marker', ['.git', '.hg'])
def test_never_offer_on_nested_or_broken_checkout(client, setup_repo, monkeypatch, marker):
    folder = setup_repo
    data = options(client)
    (folder.parent / marker).write_text('invalid metadata')
    assert 'init' not in draft(client)
    assert post(client, 'project-init', **data)[0] == 409
    monkeypatch.setenv('PATH', '')
    assert 'init' not in draft(client)
    (folder.parent / marker).unlink()
    assert 'init' not in draft(client)
    assert post(client, 'project-init', **data)[0] == 409


def test_identity_trust_validation_and_failure_leave_project_untouched(client, setup_repo):
    folder = setup_repo
    data = options(client)
    assert post(client, 'project-init', **(data | {'confirm': False}))[0] == 400
    assert post(client, 'project-init', **(data | {'branch': 'bad..branch'}))[0] == 409
    assert [p.name for p in folder.iterdir()] == ['notes.txt']
    session.set_trust(folder, False)
    assert post(client, 'project-init', **data)[0] == 403
    assert not session.trust(folder)
    folder.rename(folder.with_name('original'))
    folder.mkdir()
    assert post(client, 'project-init', **(data | {'trust': True}))[0] == 409
    assert not list(folder.iterdir())
    assert not session.trust(folder)


def test_hg_bookmark_requires_explicit_commit(client, setup_repo):
    if not shutil.which('hg'):
        pytest.skip('hg unavailable')
    data = options(client, 'hg') | {'bookmark': 'review'}
    assert post(client, 'project-init', **data)[0] == 400
    assert not (setup_repo / '.hg').exists()


def test_failed_empty_commit_does_not_publish_repository(client, setup_repo, tmp_path):
    (tmp_path / '.gitconfig').write_text('[user]\n useConfigOnly = true\n')
    data = options(client) | {'empty': True}
    assert post(client, 'project-init', **data)[0] == 409
    assert [p.name for p in setup_repo.iterdir()] == ['notes.txt']
    assert post(client, 'project-init', **(data | {'empty': False}))[0] == 200


def test_only_hg_available(client, setup_repo, monkeypatch):
    if not shutil.which('hg'):
        pytest.skip('hg unavailable')
    which = shutil.which
    monkeypatch.setattr(shutil, 'which', lambda cmd, *a, **kw: None if cmd == 'git' else which(cmd, *a, **kw))
    assert draft(client)['init']['tools'] == {'hg': 'default'}
    assert post(client, 'project-init', **options(client))[0] == 409
    assert post(client, 'project-init', **(options(client, 'hg') | {'branch': 'default'}))[0] == 200
    assert hgflow.current(setup_repo)['rev'] == -1
