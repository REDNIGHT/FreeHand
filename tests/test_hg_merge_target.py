"""Mercurial composer merges follow live references and preserve private Share bindings."""
import json

import pytest

from fakes import developer_texts
from freehand import conversation_branch, hg_merge_target, hgflow, hgshares, session
from freehand.extensions.history import history
from freehand.vcs import hg
from test_hgshares import share
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, get, post

client = hg_client
repo = hg_repo


def info(client, c):
    status, data = get(client, 'checkout-picker', c.dir.name, cwd=c.cwd, picker='targets')
    assert status == 200, data
    return data


def submit(client, c, state, choice=None, *, incoming=False):
    action = 'merge-from-main' if incoming else 'merge'
    return post(client, 'merge-target', c.dir.name, action='select' if choice else action, confirm=True,
                branch=state['branch'], bookmark=state['bookmark'], expected_cwd=str(c.cwd),
                sourceId=state['sourceId'], targetId=state.get('targetId'), target=state['target'],
                destination=choice or state.get('destination'))


def edit(root, text):
    (root / 'code').write_text(text)
    hg(root, 'commit', '-m', text)


@pytest.fixture
def task(client, repo, monkeypatch):
    hg(repo, 'bookmark', 'stable')
    c = share(client, branch='topic')
    sent = []

    def send(text, *, mode):
        sent.append((text, mode))
        return 'started'

    monkeypatch.setattr(c, 'send', send)
    return c, sent


def test_same_branch_private_bookmarks_and_stale_request(client, repo, task):
    c, sent = task
    initial = info(client, c)
    assert initial['merged']
    assert submit(client, c, initial) == (200, {'merged': True})
    assert not history(c.dir)
    edit(c.cwd, 'topic changes')
    source = hgflow.current(c.cwd)
    before = info(client, c)
    assert not before['merged'] and before['destination']['bookmark'] == 'stable'
    assert submit(client, c, before) == (200, {'merged': True})
    note, = developer_texts(c.agent.items)
    event = json.loads(note.split('：', 1)[1])
    assert event['from'] == event['current'] == {'branch': 'default', 'bookmark': 'topic'}
    assert event['to'] == {'branch': 'default', 'bookmark': 'stable'}
    assert hgflow.current(c.cwd) == source and hgflow.current(repo)['bookmark'] == 'stable'
    assert hgflow.current(repo)['node'] == source['node'] and info(client, c)['merged']
    assert submit(client, c, before)[0] == 409 and not sent
    edit(c.cwd, 'another change')
    assert not info(client, c)['merged']


def test_named_branch_preserves_both_checkouts(client, repo, task):
    c, sent = task
    hg(c.cwd, 'branch', 'feature')
    edit(c.cwd, 'feature changes')
    source = hgflow.current(c.cwd)
    assert submit(client, c, info(client, c)) == (200, {'merged': True})
    main = hgflow.current(repo)
    assert main['branch'] == 'default' and main['bookmark'] == 'stable' and not main['merging']
    assert hgflow.current(c.cwd) == source and info(client, c)['merged'] and not sent
    assert (repo / 'code').read_text() == 'feature changes'


def test_return_merge_uses_history_and_content_not_commit_message(client, repo, task):
    c, sent = task
    hg(c.cwd, 'branch', 'feature')
    edit(c.cwd, 'feature changes')
    assert submit(client, c, info(client, c)) == (200, {'merged': True})
    main = hgflow.current(repo)['node']
    hg(c.cwd, 'merge', '-r', main)
    hg(c.cwd, 'commit', '-m', 'Merge default into feature')
    after = info(client, c)
    assert after['merged'] and not after['incoming']
    assert (after['ahead'], after['behind']) == (1, 0)
    edit(repo, 'main advances')
    newer = info(client, c)
    assert newer['merged'] and newer['incoming']
    assert submit(client, c, newer, incoming=True) == (200, {'merged': True})
    again = info(client, c)
    assert again['merged'] and not again['incoming']
    edit(c.cwd, 'new work')
    assert not info(client, c)['merged'] and not sent


def test_return_merge_with_extra_content_is_still_pending(client, repo, task):
    c, sent = task
    hg(c.cwd, 'branch', 'feature')
    edit(c.cwd, 'feature changes')
    assert submit(client, c, info(client, c)) == (200, {'merged': True})
    hg(c.cwd, 'merge', '-r', hgflow.current(repo)['node'])
    (c.cwd / 'code').write_text('extra work during merge')
    hg(c.cwd, 'commit', '-m', hg_merge_target.SYNC_MESSAGE)
    after = info(client, c)
    assert not after['merged'] and not after['incoming'] and not sent


def test_same_names_bound_to_share_and_invalidated_on_switch(client, repo, task, monkeypatch):
    c, sent = task
    other = share(client, branch='stable')
    checked = []
    check = hg_merge_target._check

    def record(main, root, records):
        checked.append(root)
        return check(main, root, records)

    with monkeypatch.context() as patch:
        patch.setattr(hg_merge_target, '_check', record)
        before = info(client, c)
    assert checked == [repo]
    assert [row['bookmark'] for row in before['targets']] == ['', 'stable']
    assert all(row['path'] == str(repo) for row in before['targets'])
    choice = {'path': str(other.cwd)}
    assert submit(client, c, before, choice)[0] == 200
    assert submit(client, c, before)[0] == 409
    main = hgflow.current(repo)
    for text in ('topic changes', 'next change'):
        edit(c.cwd, text)
        state = info(client, c)
        assert state['destination'] == dict(choice, branch='default', bookmark='stable')
        assert submit(client, c, state) == (200, {'merged': True})
        target = hgflow.current(other.cwd)
        assert target['node'] == state['sourceId'] and target['bookmark'] == 'stable'
        assert (other.cwd / 'code').read_text() == text and hgflow.current(repo) == main
        assert (repo / 'code').read_text() == 'initial\n'
    hg(other.cwd, 'bookmark', 'moved')
    assert not info(client, c)['target'] and not sent


def test_conflict_aborts_and_hands_off_once(client, repo, task):
    c, sent = task
    edit(c.cwd, 'feature')
    edit(repo, 'main')
    source, main = hgflow.current(c.cwd), hgflow.current(repo)
    code, result = submit(client, c, info(client, c))
    assert code == 200 and not result['merged'] and result['handoff'] == 'started', result
    assert len(sent) == 1 and sent[0][1] == 'queue' and '冲突' in sent[0][0]
    assert '先在当前分支合入主线' in sent[0][0] and '活动书签' in sent[0][0]
    assert hgflow.current(c.cwd) == source and hgflow.current(repo) == main
    assert (repo / 'code').read_text() == 'main'


def test_legacy_merge_back_keeps_branch_and_waits_for_review(client, repo):
    sid = create(client)
    c = share(client, mode='branch', branch='feature')
    edit(c.cwd, 'feature changes')
    code, data = post(client, 'git', sid, action='merge-back', path=str(c.cwd),
                      commit=hgflow.current(c.cwd)['node'], confirm=True)
    assert code == 200 and data['result'] == 'pending', data
    assert hgflow.current(repo)['merging'] and hgflow.current(repo)['branch'] == 'default'


def test_busy_share_does_not_queue_merge(client, repo, task, monkeypatch):
    c, sent = task
    edit(repo, 'incoming')
    state = info(client, c)
    monkeypatch.setattr(c, 'busy', True)
    code, result = submit(client, c, state, incoming=True)
    assert code == 200 and not result['merged'] and '正在使用' in result['reason']
    assert not sent and not history(c.dir) and not c.agent.items


def test_refuse_unrelated_target_and_protect_uncommitted_work(client, repo, task, tmp_path):
    c, sent = task
    edit(c.cwd, 'topic changes')
    state = info(client, c)
    foreign = dict(state['destination'], path=str(tmp_path))
    assert submit(client, c, state, foreign)[0] == 409 and not sent
    (repo / 'code').write_text('uncommitted')
    code, result = submit(client, c, state)
    assert code == 200 and not result['merged'] and not sent
    assert '未提交' in result['reason'] and (repo / 'code').read_text() == 'uncommitted'
    assert not hgflow.current(repo)['merging']


@pytest.mark.parametrize('named', [False, True])
def test_integrate_on_source_before_updating_main(client, repo, task, named):
    c, sent = task
    if named:
        hg(c.cwd, 'branch', 'feature')
    edit(c.cwd, 'feature changes')
    (repo / 'other').write_text('main only')
    hg(repo, 'add', 'other')
    hg(repo, 'commit', '-m', 'main changes')
    state = info(client, c)
    assert state['incoming'] and not state['merged']
    assert submit(client, c, state) == (200, {'merged': True})
    assert hg(c.cwd, 'parents', '-r', '.', '-T', '{node} ').split() == [state['sourceId'], state['targetId']]
    if named:
        parents = hg(repo, 'parents', '-r', '.', '-T', '{node} ').split()
        assert parents == [state['targetId'], hgflow.current(c.cwd)['node']]
    else:
        assert hgflow.current(repo)['node'] == hgflow.current(c.cwd)['node']
    assert [e['type'] for e in history(c.dir)] == ['merge_success']
    assert (c.cwd / 'other').read_text() == 'main only' and (repo / 'code').read_text() == 'feature changes'
    assert hgflow.current(repo)['bookmark'] == 'stable' and hgflow.current(repo)['branch'] == 'default'
    here = hgflow.current(c.cwd)
    assert here['branch'] == ('feature' if named else 'default') and here['bookmark'] == 'topic'
    assert info(client, c)['merged'] and not sent
    edit(c.cwd, 'more changes')
    assert not info(client, c)['merged']


@pytest.mark.parametrize('named', [False, True])
def test_merge_from_main_leaves_selected_share_intact(client, repo, task, named):
    c, sent = task
    if named:
        hg(c.cwd, 'branch', 'feature')
        edit(c.cwd, 'keep feature')
    (repo / 'other').write_text('main only')
    hg(repo, 'add', 'other')
    hg(repo, 'commit', '-m', 'main changes')
    before = hgflow.current(repo)
    state = info(client, c)
    assert state['incoming'] and state['merged'] is not named
    assert submit(client, c, state, incoming=True) == (200, {'merged': True})
    assert hgflow.current(repo) == before and not sent
    assert (c.cwd / 'other').read_text() == 'main only' and (repo / 'code').read_text() == 'initial\n'
    here = hgflow.current(c.cwd)
    assert here['branch'] == ('feature' if named else 'default') and here['bookmark'] == 'topic'
    after = info(client, c)
    assert not after['incoming'] and after['merged'] is not named


def test_incoming_reads_committed_main_even_when_busy_and_dirty(client, repo, task, monkeypatch):
    c, sent = task
    edit(repo, 'committed')
    state = info(client, c)
    owner = client.hub.controller(create(client))
    assert owner.cwd == repo
    monkeypatch.setattr(owner, 'busy', True)
    (repo / 'code').write_text('uncommitted')
    assert submit(client, c, state, incoming=True) == (200, {'merged': True})
    assert (c.cwd / 'code').read_text() == 'committed'
    assert (repo / 'code').read_text() == 'uncommitted' and owner.busy and not sent
    assert hgflow.current(repo)['node'] == state['targetId']


def test_hg_incoming_conflict_protects_main(client, repo, task):
    c, sent = task
    edit(repo, 'main')
    edit(c.cwd, 'feature')
    before, main = hgflow.current(c.cwd), hgflow.current(repo)
    code, result = submit(client, c, info(client, c), incoming=True)
    assert code == 200 and not result['merged'] and len(sent) == 1
    assert '不要修改主线' in sent[0][0] and f'"targetFolder": "{c.cwd}"' in sent[0][0]
    assert hgflow.current(c.cwd) == before and hgflow.current(repo) == main
    assert (c.cwd / 'code').read_text() == 'feature'


@pytest.fixture
def native_source(client, repo, tmp_path):
    dest = share(client, mode='branch', branch='main')
    edit(dest.cwd, 'main changes')
    folder = tmp_path / '开发 - 功能'
    hg(repo, '--config', 'extensions.share=', 'share', '-U', str(repo), str(folder))
    hg(folder, 'update', '-r', '0')
    session.set_trust(folder, True)
    hg(folder, 'branch', '开发分支')
    (folder / 'new').write_text('topic')
    hg(folder, 'add', 'new')
    hg(folder, 'commit', '-m', 'topic changes')
    c = share(client, path=str(folder))
    ref = {'path': str(dest.cwd), 'branch': 'main', 'bookmark': ''}
    conversation_branch.save_merge(c.dir, {'hg': ref})
    return c, dest.cwd


def test_native_source_retains_registered_mainline(client, repo, native_source):
    c, dest = native_source
    state = info(client, c)
    assert state['target'] == 'main' and state['destination']['path'] == str(dest)
    assert not state['merged'] and state['incoming']
    assert submit(client, c, state, {'path': str(dest)})[0] == 200
    for folder in (repo, c.cwd):
        session.set_trust(folder, False)
        assert get(client, 'checkout-picker', c.dir.name, cwd=c.cwd, picker='targets')[0] == 409
        assert submit(client, c, state)[0] == 409
        session.set_trust(folder, True)
    assert submit(client, c, state) == (200, {'merged': True})
    assert (dest / 'new').read_text() == 'topic' and info(client, c)['merged']
    assert str(c.cwd) not in hgshares.read_json(hgshares.registry(repo))


def test_native_source_does_not_bypass_destination_or_registered_identity(client, repo, native_source):
    c, dest = native_source
    hg(c.cwd, 'bookmark', '-i', 'native-only')
    hg(dest, 'bookmark', '-i', 'registered')
    assert not hg_merge_target.mainline_bookmarks(c.cwd, draft=True)['refs']
    marks = hg_merge_target.mainline_bookmarks(repo, draft=True)['refs']
    assert [(row['path'], row['bookmark']) for row in marks] == [(str(dest), 'registered')]
    other = share(client, path=str(dest))
    assert submit(client, other, info(client, other), {'path': str(c.cwd)})[0] == 409
    registry = hgshares.registry(repo)
    records = hgshares.read_json(registry)
    records[str(c.cwd)] = {'managed': False, 'identity': hgshares.identity(dest)}
    session._atomic_write_json(registry, records)
    assert get(client, 'checkout-picker', c.dir.name, cwd=c.cwd, picker='targets')[0] == 409


@pytest.mark.parametrize('first', [0, 1])
def test_either_private_task_can_fast_forward_main_first(client, repo, monkeypatch, first):
    hg(repo, 'bookmark', 'trunk')
    tasks = [share(client, branch=name) for name in ('one', 'two')]
    edit(tasks[0].cwd, 'first task')
    edit(tasks[1].cwd, 'second task')
    before = [hgflow.current(c.cwd) for c in tasks]
    c = tasks[first]
    monkeypatch.setattr(c, 'send', lambda *args, **kw: pytest.fail('unexpected handoff'))
    assert submit(client, c, info(client, c)) == (200, {'merged': True})
    main = hgflow.current(repo)
    assert main['node'] == before[first]['node'] and main['bookmark'] == 'trunk'
    assert [hgflow.current(c.cwd) for c in tasks] == before
    assert set(hg(repo, 'heads', 'default', '-T', '{node} ').split()) == {t['node'] for t in before}


def test_branch_follows_highest_open_rev_for_both_directions(client, repo, monkeypatch):
    hg(repo, 'branch', 'main')
    edit(repo, 'main base')
    c = share(client, mode='branch', branch='feature')
    edit(c.cwd, 'feature changes')
    monkeypatch.setattr(c, 'send', lambda *args, **kw: pytest.fail('unexpected handoff'))
    other = share(client, mode='folder')
    edit(repo, 'old head')
    before = info(client, c)
    choice = next(r for r in before['targets'] if r['branch'] == 'main')
    code, stale = submit(client, c, before, choice)
    assert code == 200 and stale['targetId'] == hgflow.current(repo)['node']
    (other.cwd / 'parallel').write_text('new head')
    hg(other.cwd, 'add', 'parallel')
    hg(other.cwd, 'commit', '-d', '1 0', '-m', 'new head with older date')
    main, latest, source = [hgflow.current(tree) for tree in (repo, other.cwd, c.cwd)]
    assert latest['rev'] > main['rev'] and latest['committed'] < main['committed']
    assert submit(client, c, stale)[0] == 409
    assert submit(client, c, stale, incoming=True)[0] == 409
    state = info(client, c)
    assert state['targetId'] == latest['node'] and state['targets'].count(choice) == 1
    assert hg_merge_target.choices(c, c.cwd, c.cwd, menu=False)['targetId'] == latest['node']
    assert submit(client, c, state) == (200, {'merged': True})
    merged = info(client, c)
    parents = hg(repo, 'parents', '-r', merged['targetId'], '-T', '{node} ').split()
    assert parents == [latest['node'], merged['sourceId']]
    assert hg(c.cwd, 'parents', '-r', '.', '-T', '{node} ').split() == [source['node'], latest['node']]
    assert set(hg(repo, 'heads', 'main', '-T', '{node} ').split()) == {main['node'], merged['targetId']}
    assert submit(client, c, merged, incoming=True) == (200, {'merged': True})
    assert (c.cwd / 'parallel').read_text() == 'new head' and (c.cwd / 'code').read_text() == 'feature changes'
    assert hgflow.current(repo) == main and hgflow.current(other.cwd) == latest
    after = info(client, c)
    assert after['merged'] and not after['incoming']


def test_unbookmarked_target_ahead_of_main_can_merge(client, repo, monkeypatch):
    selected = share(client, mode='folder')
    edit(selected.cwd, 'selected change')
    c = share(client, mode='branch', branch='feature', base=hgflow.current(selected.cwd)['node'])
    edit(c.cwd, 'feature changes')
    main = hgflow.current(repo)
    monkeypatch.setattr(c, 'send', lambda *args, **kw: pytest.fail('unexpected handoff'))
    assert submit(client, c, info(client, c), {'path': str(selected.cwd)})[0] == 200
    assert submit(client, c, info(client, c)) == (200, {'merged': True})
    assert hgflow.current(repo) == main and (selected.cwd / 'code').read_text() == 'feature changes'
    assert hg(repo, 'heads', 'default', '-T', '{node}') == hgflow.current(selected.cwd)['node']


def test_stale_named_mainline_share_is_not_a_second_main(client, repo, monkeypatch):
    hg(repo, 'branch', 'main')
    edit(repo, 'main base')
    old = share(client, mode='folder')
    c = share(client, mode='branch', branch='AI')
    edit(c.cwd, 'AI changes')
    sent = []
    monkeypatch.setattr(c, 'send', lambda *args, **kw: sent.append(args))
    assert submit(client, c, info(client, c), {'path': str(old.cwd)})[0] == 200
    state = info(client, c)
    edit(repo, 'main advanced')
    folders = [repo, old.cwd, c.cwd]
    before = [hgflow.current(path) for path in folders]
    for request in (state, info(client, c)):
        status, error = submit(client, c, request)
        assert status == 409 and '主仓' in str(error), error
    assert not sent and [hgflow.current(path) for path in folders] == before
    assert hg(repo, 'heads', 'main', '-T', '{node}') == before[0]['node']


def test_incoming_uses_selected_share_even_after_main_advances(client, repo, monkeypatch):
    c = share(client, branch='task')
    selected = share(client, mode='folder')
    monkeypatch.setattr(c, 'send', lambda *args, **kw: pytest.fail('unexpected handoff'))
    assert submit(client, c, info(client, c), {'path': str(selected.cwd)})[0] == 200
    stale = info(client, c)
    edit(selected.cwd, 'selected change')
    state = info(client, c)
    assert state['incoming']
    hg(repo, 'update', '-r', state['targetId'])
    edit(repo, 'main advanced')
    main, target = hgflow.current(repo), hgflow.current(selected.cwd)
    assert submit(client, c, stale, incoming=True)[0] == 409
    assert submit(client, c, state, incoming=True) == (200, {'merged': True})
    assert hgflow.current(c.cwd)['node'] == target['node'] and (c.cwd / 'code').read_text() == 'selected change'
    assert hgflow.current(repo) == main and hgflow.current(selected.cwd) == target
    assert submit(client, c, state, incoming=True)[0] == 409


def test_main_checkout_behind_named_head_does_not_fork(client, repo, monkeypatch):
    other = share(client, mode='folder')
    c = share(client, mode='branch', branch='AI')
    (c.cwd / 'new').write_text('AI changes')
    hg(c.cwd, 'commit', '-A', '-m', 'feature')
    edit(other.cwd, 'newer default')
    monkeypatch.setattr(c, 'send', lambda *args, **kw: pytest.fail('unexpected handoff'))
    before = hgflow.current(repo)
    state = info(client, c)
    assert state['targetId'] == hgflow.current(other.cwd)['node']
    assert submit(client, c, state) == (200, {'merged': True})
    assert hgflow.current(repo) == before
    assert hg(repo, 'heads', 'default', '-T', '{node}') == info(client, c)['targetId']


def test_choose_current_share_but_never_merge_it_into_itself(client, repo, task):
    c, sent = task
    before = info(client, c)
    choice = {'path': str(c.cwd), 'branch': 'default', 'bookmark': 'topic'}
    code, selected = submit(client, c, before, choice)
    assert code == 200 and selected['destination'] == choice and selected['target'] == 'default'
    saved_state = info(client, c)
    assert all(selected[k] == saved_state[k] for k in ('target', 'sourceId', 'targetId', 'merged', 'incoming'))
    assert selected['merged'] and not selected['incoming']
    for incoming in (True, False):
        assert submit(client, c, selected, incoming=incoming)[0] == 409
    assert not sent and hgflow.current(c.cwd)['node'] == before['sourceId']


def test_unchecked_branch_survives_main_switch_and_clear(client, repo, task):
    c, sent = task
    hg(repo, 'bookmark', '--inactive')
    hg(repo, 'branch', 'release')
    edit(repo, 'release changes')
    release = hgflow.current(repo)
    before = info(client, c)
    choice = next(r for r in before['targets'] if r['branch'] == 'release')
    assert submit(client, c, before, choice)[0] == 200
    hg(repo, 'update', 'stable')
    active = hgflow.current(repo)
    state = info(client, c)
    assert state['target'] == 'release' and state['targetId'] == release['node']
    assert submit(client, c, state, incoming=True) == (200, {'merged': True})
    assert hgflow.current(repo) == active and hgflow.current(c.cwd)['bookmark'] == 'topic'
    assert (c.cwd / 'code').read_text() == 'release changes'
    assert post(client, 'merge-target', c.dir.name, action='select', expected_cwd=str(c.cwd), target='',
                branch=state['branch'], bookmark=state['bookmark'])[0] == 200
    assert not info(client, c)['target'] and not sent


def test_summary_follows_exact_bookmark_without_enumerating_refs(client, repo, task, monkeypatch):
    from freehand import merge_target
    c, _ = task
    name = 'stable.测试+1'
    hg(repo, 'bookmark', '-i', name)
    ref = {'kind': 'bookmark', 'path': str(repo), 'name': name}
    conversation_branch.save_merge(c.dir, {'hgRef': ref, 'hg': {}})
    monkeypatch.setattr(hg_merge_target, '_refs', lambda *_: pytest.fail('unexpected list'))
    assert c.opening_state()['checkoutPreview']['targetBookmark'] == name
    edit(c.cwd, 'new')
    state = merge_target.choices(c, c.cwd, menu=False)
    assert state['targets'] == [] and state['destination']['bookmark'] == name
    assert not state['merged'] and not state['incoming']
    hg(repo, 'bookmark', '-d', name)
    assert not merge_target.choices(c, c.cwd, menu=False)['target']


def test_hg_menu_counts_commits_not_local_revision_gap(client, repo, task):
    c, _ = task
    initial = info(client, c)
    assert (initial['ahead'], initial['behind']) == (0, 0)
    edit(c.cwd, 'topic one')
    edit(repo, 'main only')
    edit(c.cwd, 'topic two')
    (c.cwd / 'code').write_text('uncommitted')
    state = info(client, c)
    assert (state['ahead'], state['behind']) == (2, 1)
    summary = hg_merge_target.choices(c, c.cwd, c.cwd, menu=False)
    assert (summary['ahead'], summary['behind']) == (2, 1)
    assert not summary['merged'] and summary['incoming']


def test_candidates_only_read_main_refs(client, repo, task, monkeypatch):
    c, _ = task
    hg(repo, 'bookmark', '-i', 'release')
    monkeypatch.setattr(hgflow, 'current', lambda *_: pytest.fail('must not reread checkouts'))
    monkeypatch.setattr(hg_merge_target, '_lookup', lambda *_: pytest.fail('must not resolve private targets'))
    params = dict(cwd=c.cwd, picker='targets', candidates='1')
    status, data = get(client, 'checkout-picker', c.dir.name, mainRoot=str(c.cwd.parent), **params)
    assert status == 200 and data['mainRoot'] == str(repo)
    monkeypatch.setattr(hgshares, 'hg', lambda *_: pytest.fail('must not run hg root for a matching pointer'))
    status, data = get(client, 'checkout-picker', c.dir.name, mainRoot=str(repo), **params)
    assert status == 200 and data['mainRoot'] == str(repo)
    assert [r['bookmark'] or r['branch'] for r in data['refs']] == ['default', 'release', 'stable']
    assert all(r['path'] == str(repo) and r['node'] for r in data['refs'])
    assert 'sourceId' not in data and 'destination' not in data


def test_mainline_bookmarks_follow_their_folder_and_name(client, repo, task):
    c, sent = task
    private = share(client, branch='active').cwd
    hg(private, 'bookmark', '-i', 'stable')
    gone = share(client, branch='gone').cwd
    gone.rename(gone.with_name('moved'))
    query = dict(picker='hg-mainline-bookmarks')
    code, result = get(client, 'checkout-picker', c.dir.name, cwd=c.cwd, **query)
    assert code == 200
    assert {(r['path'], r['bookmark']) for r in result['refs']} == {
        (str(private), 'stable'), (str(private), 'active'), (str(c.cwd), 'topic')}
    ref = next(r for r in result['refs'] if r['bookmark'] == 'stable')
    assert ref == {'branch': 'default', 'bookmark': 'stable', 'path': str(private)}
    code, draft = get(client, 'checkout-picker', folder=repo, **query)
    assert code == 200 and all(r['identity'] and r['node'] for r in draft['refs'])
    assert {(r['path'], r['bookmark']) for r in draft['refs']} == {
        (r['path'], r['bookmark']) for r in result['refs']}
    before = [hgflow.current(folder) for folder in (repo, c.cwd, private)]
    assert submit(client, c, info(client, c), ref)[0] == 200
    assert [hgflow.current(folder) for folder in (repo, c.cwd, private)] == before
    assert conversation_branch.merge_prefs(c.dir)['hgRef'] == {
        'path': str(private), 'kind': 'bookmark', 'name': 'stable'}
    edit(c.cwd, 'feature')
    hg(private, 'bookmark', '-i', '-r', hgflow.current(c.cwd)['node'], 'stable')
    state = info(client, c)
    assert state['destination'] == ref and state['targetId'] == hgflow.current(c.cwd)['node']
    assert hgflow.current(private) == before[2] and hgflow.current(repo) == before[0]
    hg(private, 'bookmark', '-d', 'stable')
    assert not info(client, c)['target'] and submit(client, c, state, ref)[0] == 409
    assert not sent
