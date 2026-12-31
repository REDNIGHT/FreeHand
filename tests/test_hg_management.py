"""Local-only Mercurial management and working folder transitions."""

from freehand import session
from freehand.vcs import hg
from test_hgshares import share
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, get, post

client = hg_client
repo = hg_repo


def test_switch_share(client, repo):
    sid = create(client)
    a = share(client).cwd
    c = client.hub.controller(sid)
    c.agent.add_user_context('Remember the conversation.')
    c.mine()
    old = (c.dir / 'transcript.json').read_bytes()
    (repo / 'code').write_text('unchanged by switch')
    start = c.snaps.checkpoint('main')
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(repo.parent)})[0] == 409
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(a)})[0] == 200
    assert c.cwd == a and (a / 'code').read_text() == 'initial\n'
    assert start not in [s['commit'] for s in c.snaps.entries()]
    assert post(client, 'switch-worktree', sid, **{'from': str(a), 'path': str(repo)})[0] == 200
    assert (c.dir / 'transcript.json').read_bytes() == old
    assert c.cwd == repo and (repo / 'code').read_text() == 'unchanged by switch'


def test_manage_refs(client, repo):
    sid = create(client)

    def op(action, **args):
        status, response = post(client, 'git', sid, action=action, confirm=True, **args)
        assert status == 200, response

    hg(repo, 'bookmark', 'existing')
    op('bookmark-create', name='task')
    refs = get(client, 'hg-info', sid, cwd=repo, tab='refs')[1]
    assert refs['branches'][0]['branch'] == 'default'
    bookmarks = {item['bookmark']: item for item in refs['bookmarks']}
    assert bookmarks['existing']['active'] and not bookmarks['task']['active']
    node = bookmarks['task']['node']
    op('bookmark-rename', name='renamed', old='task', node=node)
    op('bookmark-activate', old='renamed', node=node)
    op('bookmark-deactivate', old='renamed', node=node)
    op('bookmark-delete', old='renamed', node=node)
    op('branch-create', name='feature', node=node)
    assert hg(repo, 'log', '-r', '.', '-T', '{branch}:{desc}') == 'feature:Create branch feature'
    op('branch-close', name='feature', node=hg(repo, 'log', '-r', '.', '-T', '{node}'))
    assert 'feature' not in hg(repo, 'branches')


def test_native_shelves_still_block_worktree_removal(client, repo):
    from pathlib import Path
    sid = create(client)
    status, result = post(client, 'git', sid, action='worktree-add', mode='folder', base='0')
    assert status == 200
    folder = Path(result['share'])
    (folder / 'code').write_text('modified')
    hg(folder, 'shelve', '--name', 'saved')
    assert get(client, 'hg-info', sid, cwd=repo, tab='shelves')[0] == 400
    for action in ('shelve', 'unshelve', 'shelf-delete', 'unshelve-continue'):
        assert post(client, 'git', sid, action=action, name='saved', confirm=True)[0] == 400
    assert post(client, 'git', sid, action='worktree-remove', path=str(folder), confirm=True)[0] == 409
    assert hg(folder, 'shelve', '--list', '--quiet').strip() == 'saved'


def test_remote(client, repo, tmp_path):
    sid = create(client)
    other = tmp_path / 'other'
    hg(repo, 'init', str(other))
    session.set_trust(other, True)
    path = repo / '.hg/hgrc'
    path.write_text('[ui]\nverbose = true\n')
    old = path.read_bytes()

    def op(action, **data):
        return post(client, 'git', sid, action=action, name='default', url=str(other), confirm=True, **data)

    config = dict(folder=str(repo), expected_cwd=str(repo), mainPaths=True, confirm=True,
                  name='default', url=str(other))
    assert post(client, 'git', action='remote-add', **config)[0] == 200
    assert get(client, 'hg-info', sid, cwd=repo, tab='remotes')[1]['paths'][0]['url'] == str(other)
    assert op('push')[0] == 409
    outgoing = op('outgoing')[1]
    assert outgoing['total'] == 1 and op('push', preview=outgoing['preview'])[0] == 200
    hg(other, 'update', '-r', '0')
    (other / 'code').write_text('incoming')
    hg(other, 'commit', '-m', 'other')
    incoming = op('incoming')[1]
    assert incoming['total'] == 1
    (other / 'code').write_text('more')
    hg(other, 'commit', '-m', 'next')
    assert op('pull', preview=incoming['preview'])[0] == 409
    incoming = op('incoming')[1]
    assert incoming['total'] == 2 and op('pull', preview=incoming['preview'])[0] == 200
    assert hg(repo, 'log', '-r', 'tip', '-T', '{desc}') == 'next'
    assert (repo / 'code').read_text() == 'initial\n'
    assert op('incoming')[1]['total'] == 0
    assert post(client, 'git', action='remote-remove', **config)[0] == 200
    assert path.read_bytes().startswith(old) and 'default =' not in path.read_text()


def test_trust_and_stale_operations(client, repo):
    sid = create(client)
    args = {'action': 'remote-add', 'url': 'https://example.invalid/repo', 'name': 'default', 'confirm': True}
    args.update(folder=str(repo), expected_cwd=str(repo), mainPaths=True)
    assert post(client, 'git', **{**args, 'url': 'https://example.invalid/x\n[ui]'})[0] == 400
    session.set_trust(repo, False)
    assert post(client, 'git', **args)[0] == 403
    assert not (repo / '.hg/hgrc').exists()
    session.set_trust(repo, True)
    a = share(client).cwd
    session.set_trust(a, False)
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(a)})[0] == 403
    assert client.hub.controller(sid).cwd == repo


def test_merge_branch_keeps_destination_and_checks_confirmation(client, repo):
    from freehand import hgflow
    sid = create(client)
    hg(repo, 'branch', 'feature')
    (repo / 'code').write_text('feature\n')
    hg(repo, 'commit', '-m', 'feature')
    node = hgflow.current(repo)['node']
    hg(repo, 'update', '-r', '0')
    here = hgflow.current(repo)
    args = dict(action='merge-ref', kind='branch', name='feature', node=node, base=here['node'],
                branch='default', bookmark=here['bookmark'])
    assert post(client, 'git', sid, **args)[0] == 400
    args['confirm'] = True
    for invalid in [dict(base=node), dict(node=here['node']), dict(name='default'), dict(branch='other')]:
        assert post(client, 'git', sid, **{**args, **invalid})[0] == 409
    (repo / 'code').write_text('local\n')
    assert post(client, 'git', sid, **args)[0] == 409
    assert (repo / 'code').read_text() == 'local\n'
    (repo / 'code').write_text('initial\n')
    assert post(client, 'git', sid, **args)[1] == {'result': 'pending', 'unresolved': []}
    for action in ('branch-create', 'bookmark-create'):
        assert post(client, 'git', sid, action=action, name='other', confirm=True)[0] == 409
    assert hg(repo, 'parents', '-T', '{node} ') == f"{here['node']} {node} "
    assert hgflow.current(repo)['branch'] == 'default'
    assert post(client, 'git', sid, **args)[0] == 409
    assert post(client, 'git', sid, action='commit', message='merge feature')[0] == 200
    args['base'] = hgflow.current(repo)['node']
    assert post(client, 'git', sid, **args)[1] == {'result': 'integrated'}


def test_merge_bookmark_fast_forward_in_share(client, repo):
    from freehand import hgflow
    c = share(client, branch='local')
    base = hgflow.current(c.cwd)['node']
    hg(c.cwd, 'bookmark', 'feature')
    (c.cwd / 'code').write_text('new\n')
    hg(c.cwd, 'commit', '-m', 'feature')
    node = hgflow.current(c.cwd)['node']
    hg(c.cwd, 'update', 'local')
    args = dict(action='merge-ref', kind='bookmark', name='feature', node=node, base=base,
                branch='default', bookmark='other', confirm=True)
    assert post(client, 'git', c.dir.name, **args)[0] == 409
    args['bookmark'] = 'local'
    assert post(client, 'git', c.dir.name, **args)[1] == {'result': 'fast-forward'}
    assert hgflow.current(c.cwd)['bookmark'] == 'local'
    assert hgflow.revision(c.cwd, 'feature')[0] == hgflow.revision(c.cwd, 'local')[0] == node
    assert hgflow.current(repo)['node'] == base and (repo / 'code').read_text() == 'initial\n'


def test_create_branch_commits_only_the_name_and_uses_native_bookmark_behavior(client, repo):
    from freehand import conversation_branch, hgflow

    sid = create(client)
    c = client.hub.controller(sid)
    node = hgflow.current(repo)['node']
    hg(repo, 'bookmark', 'inactive')
    hg(repo, 'bookmark', 'active')
    hg(repo, 'branch', 'feature/old')
    (repo / 'code').write_text('local edits')
    (repo / 'new').write_text('untracked')
    (repo / 'added').write_text('staged new file')
    hg(repo, 'add', 'added')
    before = hg(repo, 'status')

    def branch(name, **options):
        return post(client, 'git', sid, action='branch-create', name=name, confirm=True, **options)[0]

    assert branch('feature/new', node=node) == 409
    assert branch('feature/new', replace='feature/old') == 409
    assert branch('feature/new', replace='feature/old', node='0' * 40) == 409
    assert branch('feature/new', replace='other', node=node) == 409
    assert hgflow.current(repo)['branch'] == 'feature/old'
    assert branch('feature/new', replace='feature/old', node=node) == 200
    created = hgflow.current(repo)
    assert created['branch'] == 'feature/new' and created['node'] != node and not created['new_branch']
    assert created['bookmark'] == 'active'
    assert hg(repo, 'log', '-r', 'active', '-T', '{node}') == created['node']
    assert hg(repo, 'log', '-r', 'inactive', '-T', '{node}') == node
    assert hg(repo, 'log', '-r', '.', '-T', '{p1node} {files}') == node + ' '
    assert conversation_branch.assigned(c.dir, repo) == 'feature/new'
    assert 'feature/old' not in hg(repo, 'branches') and 'feature/new' in hg(repo, 'branches')
    assert hg(repo, 'status') == before
    assert (repo / 'code').read_text() == 'local edits' and (repo / 'new').read_text() == 'untracked'
    assert branch('another', replace='feature/new', node=created['node']) == 409


def test_hg_branch_commit_failure_restores_original_checkout(client, repo, monkeypatch):
    from freehand import conversation_branch, hgflow

    sid = create(client)
    c = client.hub.controller(sid)
    hg(repo, 'bookmark', 'active')
    (repo / 'code').write_text('keep this')
    real_hg = hgflow.hg

    def fail_commit(root, *args, **kwargs):
        if args[0] == 'commit':
            raise hgflow.HgError('First commit failed')
        return real_hg(root, *args, **kwargs)

    monkeypatch.setattr(hgflow, 'hg', fail_commit)
    for pending in (None, 'previous'):
        if pending:
            hg(repo, 'branch', pending)
        before = hgflow.current(repo)
        status, response = post(client, 'git', sid, action='branch-create', name='feature', confirm=True,
                                node=before['node'], replace=pending)
        assert status >= 400 and 'First commit failed' in str(response)
        assert hgflow.current(repo) == before and hg(repo, 'status') == 'M code\n'
        assert (repo / 'code').read_text() == 'keep this' and 'feature' not in hg(repo, 'branches')
        assert conversation_branch.assigned(c.dir, repo) == 'default'


def test_close_inactive_branch_from_dirty_share(client, repo):
    from freehand import hgflow
    hg(repo, 'branch', 'feature')
    (repo / 'code').write_text('incoming\n')
    hg(repo, 'commit', '-m', 'feature')
    node = hgflow.current(repo)['node']
    hg(repo, 'update', '-r', '0')
    hg(repo, 'merge', '-r', node)
    hg(repo, 'commit', '-m', 'integrate')
    c = share(client, branch='local')
    before = hgflow.current(c.cwd)
    (c.cwd / 'code').write_text('local edits')
    (c.cwd / 'new').write_text('private')
    args = dict(action='branch-close', name='feature', node=node, branch='default', base=before['node'])
    assert post(client, 'git', c.dir.name, **args)[0] == 400
    args['confirm'] = True
    for invalid in [dict(node=before['node']), dict(base=node), dict(branch='other')]:
        assert post(client, 'git', c.dir.name, **{**args, **invalid})[0] == 409
    status, result = post(client, 'git', c.dir.name, **args)
    assert status == 200, result
    closed = hg(repo, 'log', '-r', 'closed()', '-T', '{node}')
    assert closed == result['commit'] and hg(repo, 'log', '-r', closed, '-T', '{p1node}') == node
    assert hgflow.current(c.cwd) == before
    assert (c.cwd / 'code').read_text() == 'local edits' and (c.cwd / 'new').read_text() == 'private'
    assert post(client, 'git', c.dir.name, **args)[0] == 409


def test_close_branch_refuses_multiple_heads(client, repo):
    from freehand import hgflow
    sid = create(client)
    for text in ('left', 'right'):
        hg(repo, 'update', '-r', '0')
        (repo / 'code').write_text(text)
        hg(repo, 'commit', '-m', text)
    node = hgflow.current(repo)['node']
    args = dict(action='branch-close', name='default', node=node, confirm=True)
    assert post(client, 'git', sid, **args)[0] == 409
    hg(repo, 'branch', 'other')
    hg(repo, 'commit', '-m', 'other')
    assert post(client, 'git', sid, branch='other', **args)[0] == 409
    assert not hg(repo, 'log', '-r', 'closed()', '-T', '{node}')
