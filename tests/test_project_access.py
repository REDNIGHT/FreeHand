"""A project request must not need all sidebar titles, histories or worktree users."""
from freehand import checkout_activity, session
from test_no_project import record
from test_workbench import client as project, get, git

client = project


def test_known_and_historical_project_scope(client, tmp_path, monkeypatch):
    root = client.hub.cwd
    added, past, other = (tmp_path / name for name in ('added', 'past', 'other'))
    for folder in (added, past, other):
        folder.mkdir()
    client.hub.list_project(added, True)
    empty = session.create(other, interactive=True)
    old = session.create(past, interactive=True)
    record(old, 'History')
    session.set_flag(old, 'archived', True)

    def no_scan(*args, **kwargs):
        raise AssertionError('No full sidebar scan for a single project')

    monkeypatch.setattr(session, 'all_sessions', no_scan)
    monkeypatch.setattr(session, 'first_user_text', no_scan)
    for folder in (root, added, past):
        assert get(client, 'scripts', folder=folder)[0] == 200
    assert get(client, 'scripts', folder=past, project_session=old.name)[0] == 200
    assert get(client, 'scripts', folder=other, project_session=old.name)[0] == 404
    assert get(client, 'scripts', folder=other, project_session=empty.name)[0] == 404
    client.hub.list_project(past, False)
    client.hub.list_project(added, False)
    assert get(client, 'scripts', folder=past, project_session=old.name)[0] == 404
    assert get(client, 'scripts', folder=added)[0] == 404


def test_occupancy_only_on_demand_for_registered_folders(client, monkeypatch):
    from test_worktree_snapshot import refresh

    root = client.hub.cwd
    git(root, 'init', '-b', 'trunk')
    d = session.create(root, interactive=True)
    calls = []
    original = checkout_activity.occupancy

    def counted(paths, **kwargs):
        calls.append(paths)
        return original(paths, **kwargs)

    monkeypatch.setattr(checkout_activity, 'occupancy', counted)
    code, data = get(client, 'checkout-picker', folder=root, picker='draft')
    assert code == 200 and not calls and 'count' not in data['worktrees'][0]
    activity = refresh(client, None, root, folder=str(root))[-1]
    assert activity['stage'] == 'done' and calls == [[str(root)]]
    assert activity['worktrees'][0]['identity'] == data['worktrees'][0]['identity']
    user, = activity['occupancy'][str(root)]['users']
    assert user['id'] == d.name and not user['running'] and user['updated'] > 0


def test_retained_empty_session_lists_its_project_after_launch_folder_changes(client, tmp_path):
    from test_server import Client

    root = client.hub.cwd
    status, created = client.request('/api/sessions', {'title': 'Not sent'})
    assert status == 200
    sid = created['id']
    other = Client(tmp_path / 'another')
    try:
        assert other.hub.overview(None)['projects'][0]['sessions'][0]['id'] == sid
        for action in ('project-info', 'scripts', 'worktree-snapshot', 'project-skills'):
            assert get(other, action, folder=root, project_session=sid)[0] == 200
        assert get(other, 'scripts', folder=root)[0] == 200
        other.hub.list_project(root, False)
        assert get(other, 'scripts', folder=root, project_session=sid)[0] == 404
    finally:
        other.close()
