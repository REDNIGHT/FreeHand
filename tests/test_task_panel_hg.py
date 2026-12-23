"""A project-relative folder follows Mercurial shares without leaking stale writes across checkouts."""
import json
import shlex

from fakes import FakeResponses, call, say
from freehand import session, task_panel
from repl_driver import wait_until
from freehand.vcs import hg
from test_hgshares import share
from test_mercurial import client as hg_client, repo as hg_repo
from test_task_panel import endpoint, seed
from test_workbench import create, post

repo = hg_repo
client = hg_client


def test_hg_tasks_follow_share(client, repo):
    sid = create(client)
    req = endpoint(client, sid)
    main = req('bind', directory='docs/tasks', **req('binding'))
    req('refresh', **main)
    data = seed(item={'title': 'Original'}, **main)
    key, version = data['task']['id'], data['version']
    hg(repo, 'add', '.tasks')
    hg(repo, 'commit', '-m', 'task')
    other = share(client)
    checkout = endpoint(client, other.dir.name)('binding')
    assert checkout == {'cwd': str(other.cwd), 'directories': ['docs/tasks']}
    assert post(client, 'switch-worktree', sid, **{'from': str(repo), 'path': str(other.cwd)})[0] == 200
    assert req('binding') == checkout
    req('edit', 409, version=version, item={'title': 'stale'}, id=key, **main)
    req('edit', version=version, item={'title': 'In share'}, id=key, **checkout)
    (other.cwd / 'code').write_text('changed')
    hg(other.cwd, 'addremove', '.tasks')
    hg(other.cwd, 'commit', '-m', 'code and task')
    assert task_panel.Board(other.cwd / '.tasks').active[key]['title'] == 'In share'
    assert req('refresh', **checkout)['tasks'][0]['title'] == 'In share'
    assert task_panel.Board(repo / '.tasks').active[key]['title'] == 'Original'


def test_hg_precommit_update_and_turn_end(client, repo):
    final = {'status': 'pending_review', 'progress': 75, 'summary': 'hg pre-commit'}
    fake = FakeResponses([lambda _: [call('bash', 1, command=command)],
                          [say('Done.\n```json\n' + json.dumps(final) + '\n```')]])
    try:
        session.save_setting('api_base', fake.url)
        sid = create(client)
        req = endpoint(client, sid)
        main = req('bind', directory='docs/tasks', **req('binding'))
        data = seed(item={'title': 'Ship Hg', 'user_note': 'keep hg'}, **main)
        key, version = data['task']['id'], data['version']
        hg(repo, 'add', '.tasks')
        hg(repo, 'commit', '-m', 'initial tasks')
        command = (f'{session.own_command()} task update {key} --json {shlex.quote(json.dumps(final))} '
                   '&& printf code > hgcode.txt && hg add hgcode.txt && hg commit -m work')
        req('execute', id=key, version=version, **main)
        wait_until(lambda: not client.hub.controller(sid).busy, what='hg precommit turn')
    finally:
        fake.close()
    head = json.loads(hg(repo, 'cat', '-r', 'tip', f".tasks/active/{data['filename']}"))
    assert head['status'] == 'pending_review' and head['progress'] == 75 and head['user_note'] == 'keep hg'
    assert hg(repo, 'status').strip() == ''
    after = req('refresh', **main)
    assert '未重复写入' in after['message']
