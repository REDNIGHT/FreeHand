"""The visible checkout page shares its read with the composer and never runs a mutation."""
from freehand import hgflow, hgshares, workbench
from test_gitflow import repo as git_repo
from test_mercurial import client as hg_client, repo as hg_repo
from test_workbench import client as git_client, create, get

client = git_client
mercurial = hg_client
repo = hg_repo


def test_summary_only_includes_requested_git_page(client, monkeypatch):
    root = client.hub.cwd
    git_repo(root)
    sid = create(client)
    index = root / '.git/index'
    old = index.read_bytes(), index.stat().st_mtime_ns
    (root / 'a.txt').write_text('local edits')
    assert get(client, 'git-summary', sid, cwd=root.parent, tab='Worktrees')[0] == 409
    with monkeypatch.context() as m:
        def hidden(*args):
            raise AssertionError('Read a hidden page')
        m.setattr(workbench, 'listed_worktrees', hidden)
        m.setattr(workbench, 'git_history', hidden)
        status, changes = get(client, 'git-summary', sid, cwd=root, tab='Changes')
        assert status == 200 and changes['files'][0]['path'] == 'a.txt'
        assert not {'log', 'stashes', 'occupancy', 'trees'} & changes.keys()
    status, history = get(client, 'git-summary', sid, cwd=root, tab='History')
    assert status == 200 and 'initial' in history['log'] and 'files' not in history
    assert (index.read_bytes(), index.stat().st_mtime_ns) == old


def test_hg_history_skips_files_refs_and_does_not_register(mercurial, repo, monkeypatch):
    sid = create(mercurial)

    def hidden(*args):
        raise AssertionError('Read a hidden page')

    monkeypatch.setattr(hgflow, 'files', hidden)
    monkeypatch.setattr(hgflow, 'details', hidden)
    status, page = get(mercurial, 'git-summary', sid, cwd=repo, tab='History')
    assert status == 200 and page['history'][0]['desc'] == 'initial'
    assert not {'files', 'refs', 'occupancy'} & page.keys()
    assert not hgshares.registry(repo).exists()
