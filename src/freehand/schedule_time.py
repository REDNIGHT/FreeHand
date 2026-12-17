"""Minute-resolution civil schedules. Persistence and comparisons use UTC epoch seconds."""
from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def field(text: str, low: int, high: int) -> set[int]:
    values = set()
    for part in text.split(','):
        match = re.fullmatch(r'(\*|[0-9]{1,2})(?:-([0-9]{1,2}))?(?:/([0-9]{1,2}))?', part)
        if not match:
            raise ValueError('Cron 格式错误')
        first, end, step = match.groups()
        start = low if first == '*' else int(first)
        stop = int(end) if end else high if first == '*' or step else start
        stride = int(step or 1)
        if not low <= start <= stop <= high or not stride or first == '*' and end:
            raise ValueError('Cron 数值超出范围')
        values.update(range(start, stop + 1, stride))
    return values


def local_time(wall: datetime, zone: ZoneInfo) -> int | None:
    # fold=0 selects the first occurrence. Nonexistent minutes do not round-trip.
    stamp = int(wall.replace(tzinfo=zone, fold=0).timestamp())
    return stamp if datetime.fromtimestamp(stamp, zone).replace(tzinfo=None) == wall else None


class Schedule:
    def __init__(self, spec: dict):
        try:
            self.zone = ZoneInfo(spec['zone'])
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError('请选择有效的 IANA 时区') from None
        kind = spec['kind']
        self.interval = 0
        self.once = None
        if kind in ('minutes', 'hours'):
            if type(spec.get('every')) is not int or not 1 <= spec['every'] <= 10000:
                raise ValueError('间隔应为 1–10000')
            self.interval = spec['every'] * (60 if kind == 'minutes' else 3600)
            return
        if kind == 'once':
            try:
                wall = datetime.strptime(spec['time'], '%Y-%m-%dT%H:%M')
                self.once = local_time(wall, self.zone) if 1970 <= wall.year <= 9998 else None
            except (ValueError, OverflowError):
                pass
            if self.once is None:
                raise ValueError('请选择有效的日期与时间（夏令时跳过的分钟不可选）')
            return
        if kind == 'cron':
            parts = spec['cron'].split()
            if len(parts) != 5:
                raise ValueError('Cron 需要五列：分 时 日 月 周')
        elif kind in ('daily', 'weekly', 'monthly'):
            day = spec.get('day', 1)
            if type(day) is not int or not 1 <= day <= (7 if kind == 'weekly' else 31):
                raise ValueError('请选择有效的日期')
            if not re.fullmatch(r'[0-9]{2}:[0-9]{2}', spec['time']):
                raise ValueError('时间格式应为 HH:MM')
            hour, minute = spec['time'].split(':')
            parts = [minute, hour, str(day) if kind == 'monthly' else '*', '*', str(day) if kind == 'weekly' else '*']
        else:
            raise ValueError('未知的定时规则')
        self.minutes, self.hours, self.days, self.months, self.week = (
            field(text, *limits) for text, limits in zip(parts, [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)])
        )
        if 0 in self.week:
            self.week.add(7)
        self.either = not (parts[2].startswith('*') or parts[4].startswith('*'))

    def find(self, now: int, backwards: bool = False) -> int:
        """First minute after now, or last at/before now. Never enumerate missed intervals."""
        here = datetime.fromtimestamp(now, self.zone)
        date = here.date()
        hours = sorted(self.hours, reverse=backwards)
        minutes = sorted(self.minutes, reverse=backwards)
        step = timedelta(days=-1 if backwards else 1)
        # Even leap day across a non-leap century is at most eight years away.
        for i in range(366 * 9):
            dom, dow = date.day in self.days, date.isoweekday() in self.week
            if date.month in self.months and ((dom or dow) if self.either else (dom and dow)):
                for hour in hours:
                    if not i and not here.fold and (hour > here.hour if backwards else hour < here.hour):
                        continue
                    for minute in minutes:
                        stamp = local_time(datetime(date.year, date.month, date.day, hour, minute), self.zone)
                        if stamp is not None and (stamp <= now) == backwards:
                            return stamp
            date += step
        raise ValueError('该规则没有有效日期')

    def first(self, now: int) -> int:
        if self.once is not None:
            if self.once <= now:
                raise ValueError('单次任务的时间必须晚于现在')
            return self.once
        return now + self.interval if self.interval else self.find(now)

    def advance(self, due: int, now: int) -> tuple[int, int | None]:
        if self.once is not None:
            return due, None
        if self.interval:
            latest = now - (now - due) % self.interval
            return latest, latest + self.interval
        return self.find(now, backwards=True), self.find(now)
