"""Checkout reads are scoped like workbench reads; hints carry neither paths nor controller history."""
from queue import Queue

import pytest

from freehand import checkout_refresh, hgflow, hgshares, session, vcs, workbench
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get, git

client = git_client
mercurial = hg_client
repo = hg_repo


def test_only_visible_git_details_and_no_index_write(client, monkeypatch, tmp_path):
    cwd = client.hub.cwd
    git_repo(cwd)
    (cwd / 'a.txt').write_text('change')
    target = tmp_path / 'linked'
    git(cwd, 'worktree', 'add', '-b', 'linked', str(target))
    index = cwd / '.git/index'
    original = index.read_bytes(), index.stat().st_mtime_ns
    sid = create(client)
    query = dict(cwd=cwd, checkout=1, pr=0)
    assert get(client, 'git-summary', sid, **{**query, 'cwd': target})[0] == 409
    assert get(client, 'git-summary', sid, tab='bogus', **query)[0] == 400
    status, body = get(client, 'git-summary', sid, tab='Worktrees', **query)
    assert status == 200 and [r['worktree'] for r in body['worktrees']] == [str(cwd), str(target)]
    assert not {'files', 'log', 'stashes'} & body.keys()
    assert checkout_refresh.CheckoutEvents.matches(target, cwd)
    assert not checkout_refresh.CheckoutEvents.matches(tmp_path, cwd)
    with monkeypatch.context() as m:
        m.setattr(workbench, 'listed_worktrees', lambda *_: pytest.fail('hidden tab'))
        body = get(client, 'git-summary', sid, tab='History', **query)[1]
        assert 'initial' in body['log'] and 'files' not in body
        body = get(client, 'git-summary', sid, tab='Changes', **query)[1]
        assert body['files'][0]['path'] == 'a.txt' and 'log' not in body
    assert get(client, 'git-diff', sid, cwd=cwd, repository='stale', path='a.txt')[0] == 409
    assert (index.read_bytes(), index.stat().st_mtime_ns) == original
    assert session.trust(target) is None


def test_hg_summary_and_history_do_not_request_hidden_status(mercurial, repo, monkeypatch):
    sid = create(mercurial)
    query = dict(cwd=repo, checkout=1)
    monkeypatch.setattr(hgflow, 'files', lambda *_: pytest.fail('hidden Changes or Worktrees'))
    monkeypatch.setattr(hgflow, 'details', lambda *_: pytest.fail('hidden Branches or Remotes'))
    for tab in ('', 'History'):
        status, body = get(mercurial, 'git-summary', sid, tab=tab, **query)
        assert status == 200 and body['vcs'] == 'hg'
        assert ('history' in body) == bool(tab)
    assert not hgshares.registry(repo).exists()
    target = repo.parent / 'sibling'
    vcs.hg(repo, '--config', 'extensions.share=', 'share', '--relative', str(repo), str(target))
    assert checkout_refresh.CheckoutEvents.matches(target, repo)
    assert session.trust(target) is None


def test_notifications_are_live_only_and_removed_with_stream(client):
    sid, other = create(client), create(client)
    events = client.hub.workbench.checkouts
    target, source = map(client.hub.controller, (sid, other))
    before = target.seq
    inbox = Queue()
    events.watch(target, inbox)
    target.emit({'type': 'tool_end', 'name': 'bash'})
    source.emit({'type': 'tool_start', 'name': 'bash'})
    assert inbox.empty()
    source.emit({'type': 'tool_end', 'name': 'bash', 'ok': False})
    assert inbox.get_nowait() == {'_checkout': source.cwd, 'debounce': True}
    source.emit({'type': 'idle'})
    assert not inbox.get_nowait()['debounce']
    events.forget(inbox)
    source.emit({'type': 'idle'})
    assert inbox.empty()
    assert [event['type'] for event in target.replay_after(before)] == ['tool_end']
