"""Hg Share isolation, integration and ownership checks. No remote endpoints."""
from pathlib import Path

from freehand import hgflow, session
from freehand.snapshots import Snapshots
from freehand.vcs import hg
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, get, post

repo = hg_repo
client = hg_client


def share(client, **options):
    status, response = client.request('/api/sessions', {'worktree': {'vcs': 'hg', **options}})
    assert status == 200, response
    c = client.hub.controller(response['id'])
    assert session.project_path(session.info(c.dir)) == str(client.hub.cwd)
    return c


def test_isolated_shares(client, repo):
    main = create(client)
    hg(repo, 'bookmark', 'origin')
    a = share(client, branch='task', base='origin')
    b = share(client, branch='task', base='default')
    assert a.cwd != b.cwd and a.cwd.parent.name == 'hg'
    assert hgflow.current(a.cwd)['bookmark'] == hgflow.current(b.cwd)['bookmark'] == 'task'
    assert hgflow.current(repo)['bookmark'] == 'origin'
    assert a.snaps.git_dir != b.snaps.git_dir
    for c in (a, b):
        (c.cwd / 'code').write_text(c.dir.name)
    assert (repo / 'code').read_text() == 'initial\n'
    assert (a.cwd / 'code').read_text() != (b.cwd / 'code').read_text()
    assert post(client, 'git', a.dir.name, action='commit', message='one')[0] == 200
    node = hgflow.current(a.cwd)['node']
    assert node != hgflow.current(b.cwd)['node']
    assert hg(b.cwd, 'log', '-r', node, '-T', '{desc}') == 'one'
    snap = Snapshots(b.dir, b.cwd)
    start = snap.checkpoint('edit')
    (b.cwd / 'code').write_text('new')
    snap.restore(start)
    assert (b.cwd / 'code').read_text() == b.dir.name
    assert (a.cwd / 'code').read_text() == a.dir.name
    data = get(client, 'git', main)[1]
    assert len(data['worktrees']) == 3
    assert share(client, path=str(a.cwd)).cwd == a.cwd
    merge = {'action': 'merge-back', 'path': str(a.cwd), 'commit': node, 'confirm': True}
    (repo / 'unknown').write_text('keep')
    assert post(client, 'git', main, **merge)[0] == 409
    (repo / 'unknown').unlink()
    assert post(client, 'git', main, **merge)[1] == {'result': 'fast-forward'}
    assert (repo / 'code').read_text() == a.dir.name
    assert post(client, 'git', b.dir.name, action='commit', message='two')[0] == 200
    merge.update(path=str(b.cwd), commit=hgflow.current(b.cwd)['node'])
    result = post(client, 'git', main, **merge)[1]
    assert result == {'result': 'conflict', 'unresolved': ['code']}
    assert hgflow.current(repo)['merging']


def test_clean_removal(client, repo):
    sid = create(client)
    status, result = post(client, 'git', sid, action='worktree-add', mode='folder', base='0')
    assert status == 200, result
    folder = Path(result['share'])
    assert not hgflow.current(folder)['bookmark']
    args = {'action': 'worktree-remove', 'path': str(folder)}
    assert post(client, 'git', sid, **args)[0] != 200
    args['confirm'] = True
    (folder / 'other').write_text('must stay')
    assert post(client, 'git', sid, **args)[0] == 409
    (folder / 'other').unlink()
    status, result = post(client, 'git', sid, **args)
    assert status == 200, result
    assert not folder.exists() and Path(result['retired']).is_dir()
    assert (repo / 'code').is_file()


def test_external_share_trust_and_forget(client, repo, tmp_path):
    other = tmp_path / 'outside'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(other))
    sid = create(client)
    path = str(other)
    assert post(client, 'git', sid, action='worktree-register', path=path)[0] == 403
    session.set_trust(other, False)
    assert post(client, 'git', sid, action='worktree-register', path=path)[0] == 200
    c = share(client, path=path)
    assert not c.agent.cfg['project_instructions']
    client.hub.remove(c.dir.name)
    assert post(client, 'git', sid, action='worktree-remove', path=path, confirm=True)[0] != 200
    assert post(client, 'git', sid, action='worktree-forget', path=path, confirm=True)[0] == 200
    assert (other / 'code').exists()
    assert client.request('/api/sessions', {'worktree': {'vcs': 'hg', 'path': path}})[0] == 409


def test_no_remove_while_active_ignored_dirty_or_unintegrated(client, repo):
    (repo / '.hgignore').write_text('syntax: glob\n*.local\n')
    hg(repo, 'add', '.hgignore')
    hg(repo, 'commit', '-m', 'ignore')
    sid = create(client)
    c = share(client, mode='folder')
    folder = c.cwd

    def refused(reason):
        status, response = post(client, 'git', sid, action='worktree-remove', path=str(folder), confirm=True)
        assert status == 409 and reason in response['error'], response
        assert folder.is_dir()

    refused('active conversations')
    client.hub.remove(c.dir.name)
    assert folder.exists()
    (folder / 'notes.local').write_text('keep')
    refused('ignored')
    (folder / 'notes.local').unlink()
    (folder / 'code').write_text('keep')
    refused('pending')
    hg(folder, 'commit', '-m', 'independent')
    refused('unintegrated')
    hg(folder, 'update', '--check', '-r', '1')
    refused('unintegrated')
    original = folder.rename(folder.with_name('moved'))
    folder.symlink_to(original, target_is_directory=True)
    refused('replaced')
    assert (original / 'code').read_text() == 'initial\n'


def test_explicit_branch_and_divergent_merge(client, repo):
    main = create(client)
    c = share(client, mode='branch', branch='feature')
    assert hgflow.current(c.cwd)['branch'] == 'feature'
    (c.cwd / 'code').write_text('feature')
    hg(c.cwd, 'commit', '-m', 'first')
    (repo / 'other').write_text('main')
    hg(repo, 'add', 'other')
    hg(repo, 'commit', '-m', 'second')
    request = {'action': 'merge-back', 'path': str(c.cwd), 'commit': hgflow.current(c.cwd)['node']}
    assert post(client, 'git', main, **request)[0] != 200
    status, result = post(client, 'git', main, confirm=True, **request)
    assert status == 200 and result['result'] == 'diverged', result
    assert hgflow.current(repo)['merging'] and (repo / 'code').read_text() == 'feature'


def test_running_task_and_nested_terminal_block_removal(client, repo, monkeypatch):
    from types import SimpleNamespace
    sid = create(client)
    c = share(client, mode='folder')
    folder = c.cwd
    args = {'action': 'worktree-remove', 'path': str(folder), 'confirm': True}
    with monkeypatch.context() as m:
        m.setattr(c, 'busy', True)
        status, response = post(client, 'git', sid, **args)
        assert status == 409 and 'model' in response['error']
    client.hub.remove(c.dir.name)
    sub = folder / 'sub'
    sub.mkdir()
    with monkeypatch.context() as m:
        terminal = SimpleNamespace(cwd=sub, process=SimpleNamespace(poll=lambda: None))
        m.setitem(client.hub.workbench.terminals, 'nested', terminal)
        status, response = post(client, 'git', sid, **args)
        assert status == 409 and 'terminals' in response['error']
    assert folder.is_dir()
