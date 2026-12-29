"""Local commit counts for the project panel, using the machine's calendar days."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from freehand import vcs, workbench


DAY = timedelta(days=1)


def _commits(cwd: Path, start: int, end: int):
    if root := vcs.hg_root(cwd):
        log = vcs.hg(root, 'log', '-d', f'{start} 0 to {end} 0', '-T', '{date|hgdate} {p2rev}\\n')
        for line in log.splitlines():
            stamp, _, second_parent = line.split()
            yield int(stamp), int(second_parent) >= 0
        return

    # A single revision walk counts shared ancestors once. Detached worktrees have no branch ref.
    detached = [row['node'] for row in workbench.registered_worktrees(cwd, details=True)
                if not row['branch'] and row['node']]
    # Include the parent IDs in the same walk. Allow room for both SHA-256 parents of a merge.
    batch = 5_000
    skip = 0
    while True:
        log = workbench.read_git(cwd, 'log', '--format=%ct %P', f'--since-as-filter=@{start}', f'--until=@{end}',
                                 f'--max-count={batch}', f'--skip={skip}', '--branches', *detached, '--', names=[])
        workbench.require(len(log) < 1_000_000, 'Commit history output was truncated.', 409)
        lines = log.splitlines()
        for line in lines:
            stamp, *parents = line.split()
            yield int(stamp), len(parents) > 1
        if len(lines) < batch:
            return
        skip += batch


def read(cwd: Path, query: dict) -> dict:
    unit = query.get('unit', 'day')
    page = query.get('page', '0')
    workbench.require(unit in ('day', 'week') and page.isdecimal() and len(page) <= 4, 'Invalid commit range.')
    page = int(page)
    now = datetime.now()
    today = now.date()
    monday = today - today.weekday() * DAY
    day_start = today - (29 + 30 * page) * DAY
    week_start = monday - (11 + 12 * page) * 7 * DAY
    # The latest twelve weeks cover the month and the daily view, so switching needs no second read.
    weekly = not page or unit == 'week'
    start = week_start if weekly else day_start
    stop = start + (84 if weekly else 30) * DAY
    workbench.require(start.year >= 1970, 'Invalid commit range.')
    since = int(datetime.combine(start, datetime.min.time()).timestamp())
    until = int(datetime.combine(stop, datetime.min.time()).timestamp()) - 1 if page else int(now.timestamp())
    month_start = today.replace(day=1)
    all_commits, non_merges = Counter(), Counter()
    for stamp, is_merge in _commits(cwd, since, until):
        day = date.fromtimestamp(stamp)
        all_commits[day] += 1
        if not is_merge:
            non_merges[day] += 1

    def series(counts: Counter, first: date, size: int, stride: int) -> list[dict]:
        points = []
        for i in range(size):
            day = first + i * stride * DAY
            total = sum(counts[day + j * DAY] for j in range(stride))
            points.append({'start': day.isoformat(), 'end': min(today, day + (stride - 1) * DAY).isoformat(),
                           'count': total})
        return points

    def aggregate(counts: Counter) -> dict:
        result = {}
        if not page or unit == 'day':
            result['day'] = series(counts, day_start, 30, 1)
        if weekly:
            result['week'] = series(counts, week_start, 12, 7)
        if not page:
            month_total = sum(n for day, n in counts.items() if day >= month_start)
            result['summary'] = [counts[today], result['week'][-1]['count'], month_total]
        return result

    return {**aggregate(all_commits), 'without_merges': aggregate(non_merges)}
