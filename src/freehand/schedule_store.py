"""A home-local durable queue shared by Web, desktop and wake-ups."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import time
import uuid
from pathlib import Path

from freehand.schedule_time import Schedule

CONCURRENCY = 2
GRACE = 90
CATCH_UP = 86400
SCHEMA = '''
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, revision INTEGER NOT NULL, spec TEXT NOT NULL, due INTEGER
);
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, job TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    slot INTEGER, queued INTEGER NOT NULL, started INTEGER, finished INTEGER, status TEXT NOT NULL,
    session TEXT, calls INTEGER DEFAULT 0, retries INTEGER DEFAULT 0, notified INTEGER DEFAULT 0,
    UNIQUE(job, slot)
);
CREATE INDEX IF NOT EXISTS history ON runs(job, id);
CREATE INDEX IF NOT EXISTS active ON runs(finished, id);
CREATE INDEX IF NOT EXISTS pending_notices ON runs(id) WHERE NOT notified;
CREATE TABLE IF NOT EXISTS usage (
    job TEXT REFERENCES jobs(id) ON DELETE CASCADE, day INTEGER, calls INTEGER, PRIMARY KEY(job, day)
);
'''


def require(value, message):
    if not value:
        raise ValueError(message)


def overlaps(left: Path, right: Path) -> bool:
    return left.is_relative_to(right) or right.is_relative_to(left)


def validate(data: dict) -> dict:
    require(isinstance(data, dict), '缺少任务设置')
    spec = {}
    for key in ('name', 'project', 'model', 'prompt', 'skill', 'session', 'zone', 'time', 'kind', 'cron'):
        value = data.get(key, '')
        limit = {'prompt': 32000, 'project': 4096}.get(key, 200)
        require(isinstance(value, str) and len(value) <= limit and '\0' not in value, '内容过长或格式错误')
        spec[key] = value.strip()
    require(spec['name'] and spec['project'] and spec['zone'], '请填写名称、项目和时区')
    require(spec['skill'] or spec['prompt'], '请填写提示词或选择 Skill')
    for key, values in {'access': ('read', 'write'), 'workspace': ('current', 'isolated'),
                        'busy': ('skip', 'wait'), 'missed': ('skip', 'latest')}.items():
        spec[key] = data.get(key, values[0])
        require(spec[key] in values, '无效的执行策略')
    require(not spec['session'] or spec['workspace'] == 'current', '继续会话必须沿用原目录')
    for key, (default, minimum, maximum) in {'budget': (30, 1, 10000), 'timeout': (600, 10, 7200),
                                            'retries': (0, 0, 3), 'day': (1, 1, 31), 'every': (1, 1, 10000)}.items():
        value = data.get(key, default)
        require(type(value) is int and minimum <= value <= maximum, f'{key}: 请输入 {minimum}–{maximum} 的整数')
        spec[key] = value
    return spec


class Store:
    def __init__(self, home: Path, clock=time.time):
        self.home = home.resolve()
        self.path = self.home / 'scheduler.sqlite'
        self.clock = clock
        self.waiting = False

    @contextlib.contextmanager
    def transaction(self):
        with contextlib.closing(sqlite3.connect(self.path, timeout=8)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            if not db.execute('PRAGMA user_version').fetchone()[0]:
                db.executescript(SCHEMA + 'PRAGMA user_version=1;')
            with db:
                db.execute('BEGIN IMMEDIATE')
                yield db

    def used(self, db, job):
        day = int(self.clock()) // 86400
        row = db.execute('SELECT calls FROM usage WHERE job=? AND day=?', (job, day)).fetchone()
        return row[0] if row else 0

    def jobs(self):
        if not self.path.exists():
            return []
        with self.transaction() as db:
            result = []
            for job in db.execute('SELECT * FROM jobs ORDER BY rowid DESC'):
                last = db.execute('SELECT * FROM runs WHERE job=? ORDER BY id DESC LIMIT 1', (job['id'],)).fetchone()
                active = db.execute('SELECT 1 FROM runs WHERE job=? AND finished IS NULL', (job['id'],)).fetchone()
                result.append({**job, 'spec': json.loads(job['spec']), 'used': self.used(db, job['id']),
                               'active': bool(active), 'last': dict(last) if last else None})
            return result

    def history(self, job, before=0):
        with self.transaction() as db:
            rows = db.execute('SELECT * FROM runs WHERE job=? AND (?=0 OR id<?) ORDER BY id DESC LIMIT 50',
                              (job, before, before))
            return [dict(row) for row in rows]

    def notices(self):
        if not self.path.exists():
            return []
        with self.transaction() as db:
            rows = db.execute('''SELECT runs.id, session, status, spec FROM runs JOIN jobs ON runs.job=jobs.id
                                 WHERE finished IS NOT NULL AND NOT notified AND status NOT IN ('skip','busy')
                                 ORDER BY runs.finished, runs.id LIMIT 10''').fetchall()
            if rows:
                db.executemany('UPDATE runs SET notified=1 WHERE id=?', [(row['id'],) for row in rows])
            return [dict(session=r['session'], status=r['status'], name=json.loads(r['spec'])['name']) for r in rows]

    def change(self, action: str, data: dict, check):
        job = data.get('id', '')
        require(isinstance(job, str), '无效的任务编号')
        require(action in ('save', 'pause', 'enable', 'run', 'delete'), '无效操作')
        now = int(self.clock())
        if action == 'save':
            spec = validate(data.get('spec'))
            due = Schedule(spec).first(now)
            check(spec)
            if data.get('enabled') is not True:
                due = None
        with self.transaction() as db:
            if not job:
                require(action == 'save', '请选择任务')
                job = uuid.uuid4().hex
                db.execute('INSERT INTO jobs VALUES (?,1,?,?)', (job, json.dumps(spec), due))
                return job
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job,)).fetchone()
            require(row and type(data.get('revision')) is int and row['revision'] == data['revision'], '任务已变更，请刷新后再试')
            active = db.execute('SELECT 1 FROM runs WHERE job=? AND finished IS NULL', (job,)).fetchone()
            require(not active or action == 'pause', '任务正在运行，请稍后再试')
            if action == 'delete':
                db.execute('DELETE FROM jobs WHERE id=?', (job,))
                return job
            if action != 'save':
                spec = json.loads(row['spec'])
                due = row['due']
                if action == 'pause':
                    due = None
                    db.execute("UPDATE runs SET status='skip', finished=? WHERE job=? AND status IN ('queued','start')",
                               (now, job))
                elif action == 'enable':
                    require(due is None, '任务已启用')
                    due = Schedule(spec).first(now)
                else:
                    self.enqueue(db, job, spec, now)
            db.execute('UPDATE jobs SET spec=?, due=?, revision=revision+1 WHERE id=?', (json.dumps(spec), due, job))
        return job

    def enqueue(self, db, job, spec, now, slot=None, status='queued'):
        if status == 'queued' and self.used(db, job) >= spec['budget']:
            status = 'budget'
        finished = None if status == 'queued' else now
        db.execute('INSERT OR IGNORE INTO runs(job,slot,queued,status,finished) VALUES (?,?,?,?,?)',
                   (job, slot, now, status, finished))

    def dispatch(self, alive, busy):
        """Advance the cursor and reserve capacity atomically. No process launch or model I/O in this lock."""
        now = int(self.clock())
        picked = []
        with self.transaction() as db:
            for job in db.execute('SELECT * FROM jobs WHERE due<=?', (now,)).fetchall():
                key, spec = job['id'], json.loads(job['spec'])
                latest, due = Schedule(spec).advance(job['due'], now)
                status = 'queued'
                if now - latest > (GRACE if spec['missed'] == 'skip' else CATCH_UP):
                    status = 'skip'
                elif db.execute('SELECT 1 FROM runs WHERE job=? AND finished IS NULL', (key,)).fetchone():
                    status = 'busy'
                self.enqueue(db, key, spec, now, latest, status)
                db.execute('UPDATE jobs SET due=? WHERE id=?', (due, key))
            active = db.execute('''SELECT runs.*,spec FROM runs JOIN jobs ON runs.job=jobs.id
                                   WHERE finished IS NULL ORDER BY runs.id''').fetchall()
            taken = []
            for row in active:
                if row['status'] == 'queued':
                    continue
                if (row['status'] == 'start' and not 0 <= now - row['started'] <= GRACE or
                        row['status'] == 'running' and not alive(row['job'])):
                    self.end(db, row['id'], 'interrupted')
                else:
                    taken.append(Path(json.loads(row['spec'])['project']))
            for row in active:
                if row['status'] != 'queued':
                    continue
                spec, rid = json.loads(row['spec']), row['id']
                project = Path(spec['project'])
                age = now - row['queued']
                overlap = any(overlaps(p, project) for p in taken)
                if not 0 <= age <= min(spec['timeout'], 600):
                    self.end(db, rid, 'busy')
                elif overlap or busy(spec):
                    if spec['busy'] == 'skip':
                        self.end(db, rid, 'busy')
                elif len(taken) < CONCURRENCY:
                    db.execute("UPDATE runs SET status='start', started=? WHERE id=?", (now, rid))
                    taken.append(project)
                    picked.append(rid)
            self.waiting = bool(db.execute("SELECT 1 FROM runs WHERE finished IS NULL AND status='queued'").fetchone())
        return picked

    def begin(self, rid):
        with self.transaction() as db:
            row = db.execute('''SELECT job,spec,started FROM runs JOIN jobs ON job=jobs.id
                                WHERE runs.id=? AND status='start' ''', (rid,)).fetchone()
            if row and 0 <= self.clock() - row['started'] <= GRACE:
                db.execute("UPDATE runs SET status='running' WHERE id=?", (rid,))
                return row['job'], json.loads(row['spec'])

    def charge(self, rid, retry=False):
        # Debit before each provider send, even on a transport failure or a crash during the request.
        with self.transaction() as db:
            row = db.execute('''SELECT job,spec FROM runs JOIN jobs ON job=jobs.id
                                WHERE runs.id=? AND status='running' ''', (rid,)).fetchone()
            if not row:
                return False
            day = int(self.clock()) // 86400
            updated = db.execute('''INSERT INTO usage VALUES (?,?,1) ON CONFLICT(job, day)
                                    DO UPDATE SET calls=calls+1 WHERE calls<?''',
                                 (row['job'], day, json.loads(row['spec'])['budget']))
            if updated.rowcount:
                db.execute('UPDATE runs SET calls=calls+1, retries=retries+? WHERE id=?', (int(retry), rid))
                return True
            return False

    def end(self, db, rid, status):
        db.execute('UPDATE runs SET finished=?,status=? WHERE id=? AND finished IS NULL',
                   (int(self.clock()), status, rid))

    def finish(self, rid, status):
        with self.transaction() as db:
            self.end(db, rid, status)
