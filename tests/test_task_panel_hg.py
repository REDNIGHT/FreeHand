"""A project-relative folder follows Mercurial shares without leaking stale writes across checkouts."""
from freehand import task_panel
from freehand.vcs import hg
from test_hgshares import share
from test_mercurial import client as hg_client, repo as hg_repo
from test_task_panel import endpoint
from test_workbench import create, post

repo = hg_repo
client = hg_client


def test_hg_tasks_follow_share(client, repo):
    sid = create(client)
    req = endpoint(client, sid)
    main = req('bind', directory='docs/tasks', **req('binding'))
    data = req('new', revision=req('refresh', **main)['revision'], item={'title': 'Original'}, **main)
    key = data['tasks'][0]['id']
    hg(repo, 'add', 'docs')
    hg(repo, 'commit', '-m', 'task')
    other = share(client)
    checkout = endpoint(client, other.dir.name)('binding')
    assert checkout == {'cwd': str(other.cwd), 'path': 'docs/tasks'}
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(other.cwd)})[0] == 200
    assert req('binding') == checkout
    req('edit', 409, revision=data['revision'], item={'title': 'stale'}, id=key, **main)
    req('edit', revision=data['revision'], item={'title': 'In share'}, id=key, **checkout)
    (other.cwd / 'code').write_text('changed')
    hg(other.cwd, 'commit', '-m', 'code and task')
    assert task_panel.Board(other.cwd / 'docs/tasks').active[key]['title'] == 'In share'
    assert req('refresh', **checkout)['tasks'][0]['title'] == 'In share'
    assert task_panel.Board(repo / 'docs/tasks').active[key]['title'] == 'Original'
