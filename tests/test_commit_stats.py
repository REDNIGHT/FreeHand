"""Local-only histories and calendar boundaries for the project's commit chart."""
from datetime import datetime, timedelta

from freehand import commit_stats
from freehand.vcs import hg
from test_gitflow import repo as git_repo
from test_mercurial import repo as hg_repo
from test_workbench import client as project, get, git

client = project
repo = hg_repo


def test_git_includes_merge_local_branches_and_detached_worktrees_once(client, tmp_path):
    root = client.hub.cwd
    git_repo(root)
    git(root, 'checkout', '-b', 'feature')
    git(root, 'commit', '--allow-empty', '-m', 'feature')
    git(root, 'checkout', 'main')
    git(root, 'merge', '--no-ff', '-m', 'merge', 'feature')
    git(root, 'checkout', '-b', 'local-only')
    git(root, 'commit', '--allow-empty', '-m', 'local')
    git(root, 'checkout', 'main')
    other = tmp_path / 'detached'
    git(root, 'worktree', 'add', '--detach', str(other))
    git(other, 'commit', '--allow-empty', '-m', 'detached')
    remote = git(root, 'commit-tree', 'HEAD^{tree}', '-m', 'remote only').strip()
    git(root, 'update-ref', 'refs/remotes/origin/other', remote)
    code, data = get(client, 'project-commits', folder=root)
    assert code == 200 and data['summary'] == [5, 5, 5]
    assert data['day'][-1]['count'] == data['week'][-1]['count'] == 5
    ordinary = data['without_merges']
    assert ordinary['summary'] == [4, 4, 4]
    assert ordinary['day'][-1]['count'] == ordinary['week'][-1]['count'] == 4
    assert get(client, 'project-commits', folder=tmp_path)[0] == 404


def test_hg_history_includes_other_branches(repo):
    hg(repo, 'branch', 'other')
    hg(repo, 'commit', '-m', 'second')
    hg(repo, 'update', '-r', '0')
    assert commit_stats.read(repo, {})['summary'] == [2, 2, 2]
    (repo / 'other').write_text('parallel work')
    hg(repo, 'add', 'other')
    hg(repo, 'commit', '-m', 'third')
    hg(repo, 'merge', '-r', '1')
    hg(repo, 'commit', '-m', 'merge')
    data = commit_stats.read(repo, {})
    assert data['summary'] == [4, 4, 4]
    assert data['without_merges']['summary'] == [3, 3, 3]


def test_empty_git_and_invalid_range(client):
    root = client.hub.cwd
    git(root, 'init')
    assert get(client, 'project-commits', folder=root)[1]['summary'] == [0, 0, 0]
    assert get(client, 'project-commits', folder=root, unit='month')[0] == 400
    assert get(client, 'project-commits', folder=root, page=-1)[0] == 400


def test_calendar_boundaries_and_paging(tmp_path, monkeypatch):
    class Clock(datetime):
        @classmethod
        def now(cls):
            return cls(2026, 3, 1, 15)  # Sunday, first day of the month

    monkeypatch.setattr(commit_stats, 'datetime', Clock)
    dates = [Clock.now() - timedelta(days=n) for n in [0, 1, 6, 7, 29, 30, 83, 84]]
    dates.append(datetime(2026, 3, 1))
    monkeypatch.setattr(commit_stats, '_commits', lambda cwd, start, end: (
        (d.timestamp(), False) for d in dates if start <= d.timestamp() <= end))
    latest = commit_stats.read(tmp_path, {})
    assert latest['summary'] == [2, 4, 2]
    assert latest['week'][-1] == {'start': '2026-02-23', 'end': '2026-03-01', 'count': 4}
    assert sum(p['count'] for p in latest['day']) == 6
    assert sum(p['count'] for p in latest['week']) == 8
    for unit, length in [('day', 30), ('week', 12)]:
        prior = commit_stats.read(tmp_path, {'unit': unit, 'page': '1'})[unit]
        assert len(latest[unit]) == len(prior) == length
        assert prior[-1]['count'] == 1
        assert latest[unit][0]['count'] == 1
        assert datetime.fromisoformat(prior[-1]['end']) + timedelta(days=1) == datetime.fromisoformat(
            latest[unit][0]['start'])
