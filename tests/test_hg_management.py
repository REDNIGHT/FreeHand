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

    op('bookmark-create', name='task')
    refs = get(client, 'hg-info', sid, cwd=repo, tab='refs')[1]
    assert refs['branches'][0]['branch'] == 'default'
    node = refs['bookmarks'][0]['node']
    op('bookmark-rename', name='renamed', old='task', node=node)
    op('bookmark-deactivate', old='renamed', node=node)
    op('bookmark-activate', old='renamed', node=node)
    op('bookmark-deactivate', old='renamed', node=node)
    op('bookmark-delete', old='renamed', node=node)
    op('branch-create', name='feature')
    hg(repo, 'commit', '-m', 'feature')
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

    assert op('remote-add')[0] == 200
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
    assert op('remote-remove')[0] == 200
    assert path.read_bytes().startswith(old) and 'default =' not in path.read_text()


def test_trust_and_stale_operations(client, repo):
    sid = create(client)
    args = {'action': 'remote-add', 'url': 'https://example.invalid/repo', 'name': 'default', 'confirm': True}
    assert post(client, 'git', sid, **{**args, 'url': 'https://example.invalid/x\n[ui]'})[0] == 400
    session.set_trust(repo, False)
    assert post(client, 'git', sid, **args)[0] == 403
    assert not (repo / '.hg/hgrc').exists()
    session.set_trust(repo, True)
    a = share(client).cwd
    session.set_trust(a, False)
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(a)})[0] == 403
    assert client.hub.controller(sid).cwd == repo
