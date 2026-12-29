"""Local commit counts for the project panel, using the machine's calendar days."""
from __future__ import annotations

from collections import Counter
from datetime import date, datetime, timedelta
from pathlib import Path

from freehand import vcs, workbench


DAY = timedelta(days=1)


def _timestamps(cwd: Path, start: int, end: int):
    if root := vcs.hg_root(cwd):
        log = vcs.hg(root, 'log', '-d', f'{start} 0 to {end} 0', '-T', '{date|hgdate}\\n')
        for line in log.splitlines():
            yield int(line.split()[0])
        return

    # A single revision walk counts shared ancestors once. Detached worktrees have no branch ref.
    detached = [row['node'] for row in workbench.registered_worktrees(cwd, details=True)
                if not row['branch'] and row['node']]
    # Keep each batch of timestamps below the workbench's output limit.
    batch = 50_000
    skip = 0
    while True:
        log = workbench.read_git(cwd, 'log', '--format=%ct', f'--since-as-filter=@{start}', f'--until=@{end}',
                                 f'--max-count={batch}', f'--skip={skip}', '--branches', *detached, '--', names=[])
        lines = log.splitlines()
        yield from map(int, lines)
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
    counts = Counter(date.fromtimestamp(t) for t in _timestamps(cwd, since, until))

    def series(first: date, size: int, stride: int) -> list[dict]:
        points = []
        for i in range(size):
            day = first + i * stride * DAY
            total = sum(counts[day + j * DAY] for j in range(stride))
            points.append({'start': day.isoformat(), 'end': min(today, day + (stride - 1) * DAY).isoformat(),
                           'count': total})
        return points

    result = {}
    if not page or unit == 'day':
        result['day'] = series(day_start, 30, 1)
    if weekly:
        result['week'] = series(week_start, 12, 7)
    if not page:
        result['summary'] = [counts[today], result['week'][-1]['count'],
                             sum(n for day, n in counts.items() if day >= today.replace(day=1))]
    return result
