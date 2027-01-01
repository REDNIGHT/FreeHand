"""Manual checkout snapshots use isolated homes, repositories and local HTTP only."""
import json
from pathlib import Path
import urllib.request

import pytest

from freehand import checkout_activity, hgflow, session, workbench, worktree_snapshot as snapshots
from test_gitflow import client as git_client, linked
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import create, get, git, post

client = git_client
mercurial = hg_client
repo = hg_repo


def refresh(client, sid, root, **extra):
    body = json.dumps(dict(session=sid, cwd=str(root), **extra)).encode()
    headers = {'Authorization': f'Bearer {client.hub.token}', 'Content-Type': 'application/json'}
    req = urllib.request.Request(client.base + '/api/workbench/worktree-snapshot', data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=35) as response:
        return [json.loads(line) for line in response]


@pytest.mark.parametrize('kind', ['git', 'hg'])
def test_open_folder_checks_live_worktree_membership(request, kind, tmp_path):
    if kind == 'git':
        main, target, _ = linked(request.getfixturevalue('client'))
        git(target, 'switch', '-c', 'renamed')
    else:
        from freehand.vcs import hg
        main = request.getfixturevalue('repo')
        target = tmp_path / 'share'
        hg(main, '--config', 'extensions.share=', 'share', str(main), str(target))
    assert workbench.worktree_folder(main, str(target)) == target
    assert workbench.worktree_folder(target, str(main)) == main
    assert workbench.worktree_folder(main, str(main)) == main
    with pytest.raises(workbench.WorkbenchError):
        workbench.worktree_folder(main, str(tmp_path))
    target.rename(tmp_path / 'moved')
    with pytest.raises(workbench.WorkbenchError):
        workbench.worktree_folder(main, str(target))
    target.mkdir()
    with pytest.raises(workbench.WorkbenchError):
        workbench.worktree_folder(main, str(target))


def test_shared_snapshot_only_changes_on_manual_refresh(client, isolated_home, monkeypatch):
    root, other, sid = linked(client)
    empty = get(client, 'worktree-snapshot', sid, cwd=root)[1]
    assert empty['worktrees'] == [] and not (isolated_home / 'cache/worktrees').exists()
    assert get(client, 'worktree-snapshot', sid, cwd=other)[0] == 409
    user = session.create(other, interactive=True)
    session.set_title(user, 'Review')
    archived = session.create(other, interactive=True)
    session.set_title(archived, 'Archived')
    session.set_flag(archived, 'archived', True)
    stages = refresh(client, sid, root)
    assert [s['stage'] for s in stages] == ['paths', 'users', 'done']
    assert len(stages[0]['worktrees']) == 2 and not stages[0]['occupancy']
    users = stages[1]['occupancy'][str(other)]['users']
    assert [u['title'] for u in users] == ['Review']
    assert all(w['committed'] for w in stages[-1]['worktrees'])
    cache, = (isolated_home / 'cache/worktrees/git').glob('*.json')
    assert json.loads(cache.read_bytes())['occupancy'][str(other)]['users'] == users
    previous = cache.read_bytes()
    session.set_title(user, 'Changed')
    git(root, 'worktree', 'add', '-b', 'added', str(other.parent / 'third'))
    git(other, 'switch', '-c', 'moved')

    def no_scan(*a, **kw):
        pytest.fail('A cache read must not refresh the list or query occupancy')

    with monkeypatch.context() as patch:
        patch.setattr(workbench, 'registered_worktrees', no_scan)
        patch.setattr(checkout_activity, 'occupancy', no_scan)
        patch.setattr(workbench, 'git', no_scan)
        for folder in (root, other):
            cached = snapshots.read(folder)
            assert cached['root'] == str(folder) and cached['projectKey'] == empty['projectKey']
            assert cached['worktrees'] == stages[-1]['worktrees']
            assert cached['occupancy'][str(other)]['users'] == users
        assert snapshots.draft(root)['worktrees'] == cached['worktrees']
    assert cache.read_bytes() == previous
    session.set_flag(archived, 'archived', False)
    stages = refresh(client, sid, root)
    assert stages[0]['occupancy'][str(other)]['users'] == users
    updated = stages[-1]
    assert len(updated['worktrees']) == 3
    assert {u['title'] for u in updated['occupancy'][str(other)]['users']} == {'Changed', 'Archived'}
    assert [w['branch'] for w in updated['worktrees'] if w['path'] == str(other)] == ['moved']


def test_failure_keeps_previous_snapshot_and_replacement_is_not_authorized(client, monkeypatch):
    root, other, sid = linked(client)
    initial = refresh(client, sid, root)[-1]
    item = next(w for w in initial['worktrees'] if w['path'] == str(other))
    with monkeypatch.context() as patch:
        def fail(*args):
            raise PermissionError('Read only')
        patch.setattr(session, '_atomic_write_json', fail)
        assert refresh(client, sid, root)[-1]['stage'] == 'error'
    git(root, 'worktree', 'move', str(other), str(other.parent / 'moved'))
    selection = {'from': str(root), 'path': str(other), 'snapshot_identity': item['identity']}
    status, error = post(client, 'switch-worktree', sid, **selection)
    assert status == 409 and 'folder not found' in error['error']
    git(root, 'worktree', 'add', '-b', 'replacement', str(other))
    assert post(client, 'switch-worktree', sid, **selection)[0] == 409
    assert post(client, 'git', sid, action='worktree-remove', path=str(other), confirm=True,
                snapshot_identity=item['identity'])[0] == 409
    assert other.is_dir() and snapshots.read(root)['worktrees'] == initial['worktrees']


def test_hg_manual_phases_and_no_file_status(mercurial, repo, monkeypatch):
    sid = create(mercurial)
    code, reply = post(mercurial, 'git', sid, action='worktree-add', mode='bookmark', branch='review', base='0')
    assert code == 200
    other = Path(reply['share'])
    monkeypatch.setattr(hgflow, 'files', lambda *_: pytest.fail('no file status'))
    steps = refresh(mercurial, sid, repo)
    assert [item['stage'] for item in steps] == ['paths', 'users', 'ref', 'ref', 'done']
    assert steps[-1]['worktrees'][1]['bookmark'] == 'review'
    assert not any('changes' in w for w in steps[-1]['worktrees'])
    assert snapshots.read(other)['projectKey'] == steps[-1]['projectKey']
    assert snapshots.read(other)['worktrees'] == steps[-1]['worktrees']


def test_two_dialogs_share_one_manual_job(client, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading
    root, other, _ = linked(client)
    first = snapshots.refresh(client.hub.workbench, root)
    assert next(first)['stage'] == 'paths'
    waiting = threading.Event()
    job = next(iter(snapshots._active.values()))
    wait = job.result

    def join():
        waiting.set()
        return wait(timeout=10)

    monkeypatch.setattr(job, 'result', join)
    with ThreadPoolExecutor(max_workers=1) as pool:
        second = pool.submit(list, snapshots.refresh(client.hub.workbench, other))
        assert waiting.wait(5)
        result = list(first)[-1]
        reused, = second.result(timeout=10)
    assert not snapshots._active
    assert reused['stage'] == 'done' and reused['root'] == str(other)
    assert reused['refreshed'] == result['refreshed'] and reused['occupancy'] == result['occupancy']


def test_new_conversation_without_cache_and_corrupt_file(client, isolated_home):
    root, _, sid = linked(client)
    draft = snapshots.draft(root)
    assert not draft['worktrees'] and draft['here']['branch'] == 'main'
    assert draft['here']['main'] and not (isolated_home / 'cache/worktrees').exists()
    refresh(client, sid, root)
    cache, = (isolated_home / 'cache/worktrees/git').glob('*.json')
    old = dict(json.loads(cache.read_bytes()), version=1)
    for raw in ('{', json.dumps(old)):
        cache.write_text(raw)
        data = snapshots.read(root)
        assert data['invalidSnapshot'] and not data['worktrees'] and not data['occupancy']
        assert cache.read_text() == raw
    assert len(refresh(client, sid, root)[-1]['worktrees']) == 2


def test_later_occupant_still_blocks_deletion(client):
    root, target, sid = linked(client)
    saved = refresh(client, sid, root)[-1]
    assert not saved['occupancy'][str(target)]['users']
    session.create(target, interactive=True)
    tree = next(w for w in saved['worktrees'] if w['path'] == str(target))
    assert post(client, 'git', sid, action='worktree-remove', path=str(target), confirm=True,
                snapshot_identity=tree['identity'])[0] == 409
    assert target.exists() and snapshots.read(root)['occupancy'] == saved['occupancy']


def test_git_switch_and_remove_follow_live_checkout_without_refresh(client):
    root, target, sid = linked(client)
    data = refresh(client, sid, root)[-1]
    tree = next(w for w in data['worktrees'] if w['path'] == str(target))
    git(target, 'switch', '-c', 'renamed')
    git(target, 'commit', '--allow-empty', '-m', 'another commit')
    selected = dict(path=str(target), snapshot_identity=tree['identity'])
    assert post(client, 'switch-worktree', sid, **{'from': str(root)}, **selected)[0] == 200
    c = client.hub.controller(sid)
    assert c.cwd == target and session.info(c.dir)['worktree']['branch'] == 'renamed'
    assert post(client, 'switch-worktree', sid, **{'from': str(target)}, path=str(root))[0] == 200
    assert post(client, 'git', sid, action='worktree-remove', confirm=True, **selected)[0] == 200
    assert not target.exists() and git(root, 'log', '-1', '--format=%s', 'renamed').strip() == 'another commit'
    after = snapshots.read(root)
    assert after['worktrees'] == [w for w in data['worktrees'] if w['path'] != str(target)]
    assert str(target) not in after['occupancy'] and after['refreshed'] == data['refreshed']


def test_refresh_in_progress_does_not_restore_removed_tree(client):
    root, target, sid = linked(client)
    refresh(client, sid, root)
    job = snapshots.refresh(client.hub.workbench, root)
    tree = next(w for w in next(job)['worktrees'] if w['path'] == str(target))
    assert post(client, 'git', sid, action='worktree-remove', path=str(target), confirm=True,
                snapshot_identity=tree['identity'])[0] == 200
    final = list(job)[-1]
    assert [w['path'] for w in final['worktrees']] == [str(root)]
    assert snapshots.read(root)['worktrees'] == final['worktrees']
    assert str(target) not in final['occupancy']


@pytest.mark.parametrize('first_scan, second_scan, fail', [
    (False, True, False), (True, True, False), (True, False, False), (False, True, True),
])
def test_hg_overlapping_discovery(mercurial, repo, tmp_path, monkeypatch, first_scan, second_scan, fail):
    import threading
    from concurrent.futures import ThreadPoolExecutor
    from freehand.vcs import hg

    external = tmp_path / 'fresh-share'
    hg(repo, '--config', 'extensions.share=', 'share', str(repo), str(external))
    session.set_trust(external, True)
    first = snapshots.refresh(mercurial.hub.workbench, repo, first_scan)
    assert next(first)['stage'] == 'paths'
    waiting = threading.Event()
    job = next(iter(snapshots._active.values()))
    method = 'result' if first_scan else 'exception'
    wait = getattr(job, method)

    def join():
        waiting.set()
        return wait(timeout=15)

    monkeypatch.setattr(job, method, join)
    with ThreadPoolExecutor(max_workers=1) as pool:
        second = pool.submit(list, snapshots.refresh(mercurial.hub.workbench, repo, second_scan))
        assert waiting.wait(5)
        if fail:
            with pytest.raises(OSError):
                first.throw(OSError('cannot refresh'))
        else:
            result = list(first)[-1]
            assert ('scan' in result) is first_scan
        steps = second.result(timeout=20)
    end = steps[-1]
    assert end['stage'] == 'done' and 'scan' in end and not snapshots._active
    assert (len(steps) == 1) is first_scan
    assert any(w['path'] == str(external) for w in end['worktrees'])
    assert snapshots.read(repo)['worktrees'] == end['worktrees']
