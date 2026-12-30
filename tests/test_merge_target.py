"""Local branch targets, merge notes and explicit handoff with an offline provider."""
from __future__ import annotations

import json

import pytest

from fakes import developer_texts
from freehand.control_events import ControlError
from freehand.extensions.history import history
from test_gitflow import repo, worktree_controller
import test_workbench as wb
from test_workbench import git, post
from test_workspace_context import model as responses

client = wb.client
model = responses


@pytest.fixture()
def checkout(client, monkeypatch):
    main = client.hub.cwd
    repo(main)
    git(main, 'branch', 'release')
    c = worktree_controller(client, 'feature/login')
    sent = []

    def send(text, *, mode):
        sent.append((text, mode))
        return 'queued' if c.busy else 'started'

    monkeypatch.setattr(c, 'send', send)
    return c, sent


def status(client, c):
    code, info = wb.get(client, 'checkout-picker', c.dir.name, cwd=c.cwd, picker='targets')
    assert code == 200, info
    return info


def submit(client, c, state, target=None, *, incoming=False):
    action = 'merge-from-main' if incoming else 'merge'
    return post(client, 'merge-target', c.dir.name, expected_cwd=str(c.cwd), branch=state['branch'],
                action='select' if target else action, target=target or state['target'], confirm=not target,
                sourceId=state['sourceId'], targetId=state['targetId'])


def commit(folder, text):
    (folder / 'a.txt').write_text(text)
    git(folder, 'commit', '-am', text)


@pytest.mark.parametrize('target', ['main', 'release'])
def test_manual_merge_into_checked_out_or_temporary_branch(client, checkout, target):
    c, sent = checkout
    initial = status(client, c)
    assert initial['target'] == 'main' and initial['merged']
    assert submit(client, c, initial) == (200, {'merged': True})
    assert not history(c.dir)
    if target == 'release':
        assert submit(client, c, initial, target)[0] == 200
    commit(c.cwd, 'update')
    before = status(client, c)
    assert not before['merged'] and before['target'] == target
    trees = git(c.cwd, 'worktree', 'list', '--porcelain').count('worktree ')
    assert submit(client, c, before) == (200, {'merged': True})
    assert status(client, c)['merged'] and not sent
    assert [e['type'] for e in history(c.dir)] == ['merge_success']
    assert len(c.agent.items) == 1 and c.asked_count() == 0
    assert '手动合并成功' in developer_texts(c.agent.items)[0]
    assert git(c.cwd, 'worktree', 'list', '--porcelain').count('worktree ') == trees
    assert git(c.cwd, 'branch', '--show-current').strip() == 'feature/login'
    assert git(c.cwd, 'rev-parse', target).strip() == before['sourceId']
    assert git(c.cwd, 'show', f'{target}:a.txt') == 'update'
    assert (client.hub.cwd / 'a.txt').read_text() == ('update' if target == 'main' else 'one\n')
    commit(c.cwd, 'again')
    assert not status(client, c)['merged']


@pytest.mark.parametrize('incoming', [False, True])
def test_merge_note_survives_reopen_without_starting_or_repeating_a_turn(client, model, checkout, incoming):
    c, sent = checkout
    assert c.turn('before merge', [])
    c._wait_snapshot()
    commit(client.hub.cwd if incoming else c.cwd, 'change')
    assert submit(client, c, status(client, c), incoming=incoming) == (200, {'merged': True})
    assert submit(client, c, status(client, c), incoming=incoming) == (200, {'merged': True})
    assert len(model.requests) == 1 and not sent and c.asked_count() == 1
    saved = json.loads((c.dir / 'transcript.json').read_text())['items']
    note = developer_texts(saved)[-1]
    assert '手动合并成功' in note
    event = json.loads(note.split('：', 1)[1])
    current, main = {'branch': 'feature/login'}, {'branch': 'main'}
    assert event == {'from': main if incoming else current, 'to': current if incoming else main, 'current': current}
    c.closed = True
    client.hub.controllers.pop(c.dir.name)
    resumed = client.hub.controller(c.dir.name)
    for message in ('continue', 'another question'):
        assert resumed.turn(message, [])
        resumed._wait_snapshot()
        assert developer_texts(model.requests[-1]['input']).count(note) == 1
    assert len(model.requests) == 3 and resumed.asked_count() == 3
    assert [e['type'] for e in history(c.dir)].count('merge_success') == 1


def test_history_busy_after_merge_does_not_request_another_merge(client, checkout, monkeypatch):
    c, sent = checkout
    commit(c.cwd, 'change')

    def busy():
        raise ControlError('another window')

    monkeypatch.setattr(c, 'session_lock', busy)
    code, error = submit(client, c, status(client, c))
    assert code == 409 and '合并已成功' in str(error)
    assert status(client, c)['merged'] and not sent and not c.agent.items
    assert [e['type'] for e in history(c.dir)] == ['merge_success']


def test_stale_merge_rejected_without_starting_ai(client, checkout):
    c, sent = checkout
    commit(c.cwd, 'feature')
    before = status(client, c)
    commit(client.hub.cwd, 'main')
    assert submit(client, c, before)[0] == 409
    assert submit(client, c, before, 'missing')[0] == 409
    assert not sent


def test_conflict_rolls_back_and_sends_one_message(client, checkout):
    c, sent = checkout
    commit(c.cwd, 'feature')
    commit(client.hub.cwd, 'main')
    code, result = submit(client, c, status(client, c))
    assert code == 200 and result['handoff'] == 'started' and not result['merged'], result
    assert not git(client.hub.cwd, 'status', '--porcelain')
    assert (client.hub.cwd / 'a.txt').read_text() == 'main'
    assert len(sent) == 1 and sent[0][1] == 'queue'
    assert all(s in sent[0][0] for s in ('feature/login', 'main', str(c.cwd), '已撤销', '先在当前分支合入主线',
                                         '验证通过后再合回主线', '--ff-only', '留在原分支'))
    assert git(c.cwd, 'branch', '--show-current').strip() == 'feature/login'
    assert not git(c.cwd, 'status', '--porcelain') and (c.cwd / 'a.txt').read_text() == 'feature'
    assert not history(c.dir) and not c.agent.items


def test_clean_busy_destination_merges_without_handoff(client, checkout, monkeypatch):
    c, sent = checkout
    main = client.hub.cwd
    owner = client.hub.controller(wb.create(client))
    monkeypatch.setattr(owner, 'busy', True)
    commit(c.cwd, 'from feature')
    assert submit(client, c, status(client, c)) == (200, {'merged': True})
    assert (main / 'a.txt').read_text() == 'from feature' and not sent
    assert owner.busy

    commit(c.cwd, 'second change')
    (main / 'a.txt').write_text('keep local changes')
    before = git(main, 'rev-parse', 'HEAD')
    code, result = submit(client, c, status(client, c))
    assert code == 200 and not result['merged'] and '未提交' in result['reason']
    assert git(main, 'rev-parse', 'HEAD') == before and (main / 'a.txt').read_text() == 'keep local changes'
    assert not sent


def test_busy_conversation_does_not_queue_merge(client, checkout, monkeypatch):
    c, sent = checkout
    commit(c.cwd, 'feature')
    state = status(client, c)
    monkeypatch.setattr(c, 'busy', True)
    code, result = submit(client, c, state)
    assert code == 200 and not result['merged'] and '占用' in result['reason']
    assert not sent and not history(c.dir) and not c.agent.items


def test_conflict_delivery_failure_is_reported(client, checkout, monkeypatch):
    c, _ = checkout
    commit(c.cwd, 'feature')
    commit(client.hub.cwd, 'main')
    state = status(client, c)

    def reject(*args, **kwargs):
        raise ControlError('unavailable')

    monkeypatch.setattr(c, 'send', reject)
    assert submit(client, c, state)[1]['deliveryError'] == 'unavailable'
    assert (client.hub.cwd / 'a.txt').read_text() == 'main'


def test_preserve_existing_pending_merge_and_keep_selections_per_chat(client, checkout):
    c, sent = checkout
    main = client.hub.cwd
    second = wb.create(client)
    other = client.hub.controller(second)
    assert submit(client, other, status(client, other), 'release')[0] == 200
    assert status(client, c)['target'] == 'main'
    assert status(client, other)['target'] == 'release'
    commit(c.cwd, 'new work')
    git(main, 'switch', 'release')
    git(main, 'commit', '--allow-empty', '-m', 'release')
    git(main, 'switch', 'main')
    git(main, 'merge', '--no-ff', '--no-commit', 'release')
    pending = git(main, 'rev-parse', 'MERGE_HEAD')
    code, result = submit(client, c, status(client, c))
    assert code == 200 and not result['merged'] and not sent
    assert '未完成' in result['reason'] and git(main, 'rev-parse', 'MERGE_HEAD') == pending


def diverge(client, c):
    main = client.hub.cwd
    (main / 'main-only').write_text('main')
    git(main, 'add', 'main-only')
    git(main, 'commit', '-m', 'main update')
    commit(c.cwd, 'feature')
    return status(client, c)


def test_merge_on_source_then_fast_forward_main(client, checkout):
    c, sent = checkout
    main = client.hub.cwd
    state = diverge(client, c)
    assert submit(client, c, state) == (200, {'merged': True})
    assert git(c.cwd, 'rev-parse', 'HEAD^1', 'HEAD^2').split() == [state['sourceId'], state['targetId']]
    assert git(c.cwd, 'rev-parse', 'HEAD') == git(main, 'rev-parse', 'HEAD')
    assert (c.cwd / 'main-only').read_text() == 'main' and (main / 'a.txt').read_text() == 'feature'
    assert git(c.cwd, 'branch', '--show-current').strip() == 'feature/login' and not sent
    assert git(main, 'branch', '--show-current').strip() == 'main'
    assert [e['type'] for e in history(c.dir)] == ['merge_success']
    after = status(client, c)
    assert after['merged'] and not after['incoming']


def test_failed_commit_without_conflicts_does_not_request_ai(client, checkout, monkeypatch):
    from freehand import merge_target
    c, sent = checkout
    state = diverge(client, c)
    run = merge_target.git

    def fail_commit(folder, *args, **kwargs):
        if args[:2] == ('merge', '--ff'):
            run(folder, 'merge', '--no-commit', *args[1:], **kwargs)
            raise merge_target.WorkbenchError('commit rejected')
        return run(folder, *args, **kwargs)

    monkeypatch.setattr(merge_target, 'git', fail_commit)
    code, result = submit(client, c, state)
    assert code == 200 and '无法提交' in result['reason'] and not sent and not history(c.dir)
    assert git(c.cwd, 'rev-parse', 'HEAD', 'main').split() == [state['sourceId'], state['targetId']]
    assert not git(c.cwd, 'status', '--porcelain')


def test_blocked_source_leaves_main_untouched(client, checkout):
    c, sent = checkout
    state = diverge(client, c)
    (c.cwd / 'main-only').write_text('untracked')
    code, result = submit(client, c, state)
    assert code == 200 and not result['merged'] and result['reason'] and not sent
    assert (c.cwd / 'main-only').read_text() == 'untracked'
    assert git(c.cwd, 'rev-parse', 'HEAD', 'main').split() == [state['sourceId'], state['targetId']]
    assert not history(c.dir)


def test_fast_forward_blocked_preserves_integration_for_retry(client, checkout):
    c, sent = checkout
    main = client.hub.cwd
    state = diverge(client, c)
    (c.cwd / 'new').write_text('feature file')
    git(c.cwd, 'add', 'new')
    git(c.cwd, 'commit', '-m', 'add file')
    (main / 'new').write_text('untracked')
    code, result = submit(client, c, status(client, c))
    assert code == 200 and not result['merged'] and not sent and not history(c.dir)
    assert (main / 'new').read_text() == 'untracked' and (c.cwd / 'main-only').read_text() == 'main'
    retry = status(client, c)
    assert retry['targetId'] == state['targetId'] and not retry['incoming'] and not retry['merged']
    (main / 'new').unlink()
    assert submit(client, c, retry) == (200, {'merged': True})
    assert git(main, 'rev-parse', 'HEAD').strip() == retry['sourceId']
    assert git(c.cwd, 'branch', '--show-current').strip() == 'feature/login'


def test_main_advances_during_integration_preserves_both_heads(client, checkout, monkeypatch):
    from freehand import merge_target
    c, sent = checkout
    main = client.hub.cwd
    state = diverge(client, c)
    merge = merge_target._merge_current

    def advance(*args):
        merge(*args)
        git(main, 'commit', '--allow-empty', '-m', 'new main work')

    monkeypatch.setattr(merge_target, '_merge_current', advance)
    assert submit(client, c, state)[0] == 409
    assert git(main, 'log', '-1', '--pretty=%s').strip() == 'new main work'
    assert git(c.cwd, 'rev-parse', 'HEAD^1', 'HEAD^2').split() == [state['sourceId'], state['targetId']]
    assert git(c.cwd, 'branch', '--show-current').strip() == 'feature/login'
    assert not history(c.dir) and not sent


@pytest.mark.parametrize('diverged', [False, True])
def test_merge_from_main_leaves_main_intact(client, checkout, diverged):
    c, sent = checkout
    main = client.hub.cwd
    if diverged:
        commit(c.cwd, 'keep feature')
    old = status(client, c)
    assert not old['incoming']
    (main / 'other').write_text('main only')
    git(main, 'add', 'other')
    git(main, 'commit', '-m', 'main change')
    assert submit(client, c, old, incoming=True)[0] == 409
    state = status(client, c)
    assert state['incoming'] and state['merged'] is not diverged
    assert submit(client, c, state, incoming=True) == (200, {'merged': True})
    assert (c.cwd / 'other').read_text() == 'main only' and (main / 'a.txt').read_text() == 'one\n'
    assert git(c.cwd, 'branch', '--show-current').strip() == 'feature/login' and not sent
    after = status(client, c)
    assert not after['incoming'] and after['targetId'] == state['targetId'] and after['merged'] is not diverged


def test_merge_from_main_conflict_aborts_in_current_checkout(client, checkout):
    c, sent = checkout
    commit(c.cwd, 'keep feature')
    commit(client.hub.cwd, 'keep main')
    code, result = submit(client, c, status(client, c), incoming=True)
    assert code == 200 and not result['merged'] and len(sent) == 1
    assert '不要修改主线' in sent[0][0] and '"target": "feature/login"' in sent[0][0]
    assert (c.cwd / 'a.txt').read_text() == 'keep feature' and not git(c.cwd, 'status', '--porcelain')
    assert (client.hub.cwd / 'a.txt').read_text() == 'keep main'


def test_select_current_as_mainline_never_merges(client, checkout):
    c, sent = checkout
    before = status(client, c)
    code, selected = submit(client, c, before, before['branch'])
    assert code == 200 and selected['target'] == selected['branch'] == 'feature/login'
    saved_state = status(client, c)
    assert all(selected[k] == saved_state[k] for k in ('target', 'sourceId', 'targetId', 'merged', 'incoming'))
    assert selected['merged'] and not selected['incoming']
    for incoming in (True, False):
        assert submit(client, c, selected, incoming=incoming)[0] == 409
    assert not sent and git(c.cwd, 'rev-parse', 'HEAD').strip() == before['sourceId']


@pytest.mark.parametrize('incoming', [False, True])
def test_merge_reads_only_source_and_main_refs(client, checkout, monkeypatch, incoming):
    from freehand import merge_target
    c, _ = checkout
    state = diverge(client, c)
    heads = merge_target.local_heads

    def limited(root, *branches):
        assert branches == ('feature/login', 'main')
        return heads(root, *branches)

    monkeypatch.setattr(merge_target, 'local_heads', limited)
    assert submit(client, c, state, incoming=incoming) == (200, {'merged': True})


def test_summary_limits_refs_and_keeps_both_directions(client, checkout, monkeypatch):
    from freehand import conversation_branch, merge_target
    c, _ = checkout
    commit(c.cwd, 'topic')
    commit(client.hub.cwd, 'main')
    full = merge_target.choices(c, c.cwd)
    calls = []
    read = merge_target.read_git

    def record(path, *args, **kwargs):
        calls.append(args)
        return read(path, *args, **kwargs)

    monkeypatch.setattr(merge_target, 'read_git', record)
    state = merge_target.choices(c, c.cwd, menu=False)
    assert state['branches'] == [] and state['incoming'] and not state['merged']
    assert all(state[key] == full[key] for key in ('branch', 'sourceId', 'target', 'targetId', 'incoming', 'merged'))
    refs = [args[-2:] for args in calls if args[0] == 'for-each-ref']
    assert refs == [('refs/heads/feature/login', 'refs/heads/main')]
    calls.clear()
    conversation_branch.save_merge(c.dir, {'target': ''})
    assert merge_target.choices(c, c.cwd, menu=False)['target'] == ''
    assert calls == [('branch', '--show-current')]


def test_mainline_summary_only_returns_incoming_count(client, checkout):
    from freehand import conversation_branch, merge_target
    c, _ = checkout
    initial = status(client, c)
    assert (initial['ahead'], initial['behind']) == (0, 0)
    commit(c.cwd, 'one more')
    commit(c.cwd, 'two more')
    commit(client.hub.cwd, 'on main')
    (c.cwd / 'a.txt').write_text('not committed')
    both = status(client, c)
    assert (both['ahead'], both['behind']) == (2, 1)
    summary = merge_target.choices(c, c.cwd, menu=False)
    assert 'ahead' not in summary and summary['behind'] == 1
    assert not summary['merged'] and summary['incoming']
    conversation_branch.save_merge(c.dir, {'target': ''})
    assert 'ahead' not in status(client, c)
