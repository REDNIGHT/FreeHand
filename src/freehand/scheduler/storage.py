"""One revocable wake plan per conversation. Consume a deadline and record its attempt in one transaction."""
from __future__ import annotations

import contextlib
import json
import sqlite3
import time
import uuid
from pathlib import Path

from freehand import session

from .decision import decision

CONCURRENCY = 2
GRACE = 90
BUDGET = 30
TIMEOUT = 1800
SCHEMA = '''
CREATE TABLE IF NOT EXISTS plans (
    sid TEXT PRIMARY KEY, revision TEXT NOT NULL, spec TEXT NOT NULL, due INTEGER, trigger TEXT,
    state TEXT NOT NULL, reason TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, sid TEXT NOT NULL REFERENCES plans(sid) ON DELETE CASCADE,
    revision TEXT NOT NULL, kind TEXT NOT NULL, queued INTEGER NOT NULL, started INTEGER, finished INTEGER,
    status TEXT NOT NULL, calls INTEGER DEFAULT 0, notified INTEGER DEFAULT 0,
    stop INTEGER DEFAULT 0, reason TEXT DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS single_active ON attempts(sid) WHERE finished IS NULL;
CREATE INDEX IF NOT EXISTS recent ON attempts(sid,id);
CREATE INDEX IF NOT EXISTS notices ON attempts(id) WHERE NOT notified;
CREATE TABLE IF NOT EXISTS debits (sid TEXT, day INTEGER, calls INTEGER, PRIMARY KEY(sid,day));
'''


def require(value, message):
    if not value:
        raise ValueError(message)


def overlaps(left: Path, right: Path) -> bool:
    return left.is_relative_to(right) or right.is_relative_to(left)


def conflict(left, right):
    return overlaps(Path(left['project']), Path(right['project']))


def approved(spec):
    # Only an explicit save in the conversation-permissions form authorizes a native turn.
    return spec.get('execution') == 'conversation' and spec.get('kind') in ('delay', 'once')


def revision():
    return uuid.uuid4().hex


class Store:
    def __init__(self, home: Path, clock=time.time):
        self.home = home.resolve()
        self.path = self.home / 'scheduler.sqlite'
        self.clock = clock
        config = session.load_settings().get('scheduler', {})
        self.budget, self.timeout = BUDGET, TIMEOUT
        if isinstance(config, dict):
            calls, timeout = config.get('daily_calls'), config.get('timeout_s')
            if type(calls) is int and 0 < calls <= 2**31 - 1:
                self.budget = calls
            if type(timeout) is int and 0 < timeout <= 86400:
                self.timeout = timeout
        self.waiting = False

    def now(self):
        return int(self.clock())

    @contextlib.contextmanager
    def transaction(self, *, write=True):
        with contextlib.closing(sqlite3.connect(self.path, timeout=8)) as db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA foreign_keys=ON')
            version = db.execute('PRAGMA user_version').fetchone()[0]
            if version == 0 and not db.execute('SELECT 1 FROM sqlite_master').fetchone():
                db.executescript('BEGIN IMMEDIATE;' + SCHEMA + 'PRAGMA user_version=2; COMMIT;')
            else:
                require(version == 2, '无法读取此版本的定时任务数据库，请先检查数据目录')
            with db:
                db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
                yield db

    def get(self, sid):
        if not self.path.exists():
            return None
        with self.transaction(write=False) as db:
            plan = db.execute('SELECT * FROM plans WHERE sid=?', (sid,)).fetchone()
            if not plan:
                return None
            runs = db.execute('SELECT * FROM attempts WHERE sid=? ORDER BY id DESC LIMIT 15', (sid,))
            used = db.execute('SELECT calls FROM debits WHERE sid=? AND day=?', (sid, self.now() // 86400)).fetchone()
            result = {**plan, 'spec': json.loads(plan['spec']), 'runs': [dict(r) for r in runs],
                      'used': used[0] if used else 0, 'budget': self.budget}
            if not approved(result['spec']):
                result.update(state='unconfirmed', due=None)
            return result

    def summary(self, sid):
        if not self.path.exists():
            return None
        # A single SELECT sees a consistent snapshot without claiming the scheduler's writer lock.
        with contextlib.closing(sqlite3.connect(self.path.as_uri() + '?mode=ro', uri=True, timeout=0)) as db:
            db.row_factory = sqlite3.Row
            row = db.execute('''SELECT p.state, p.due, p.trigger, p.spec, a.status AS active
                                FROM plans p LEFT JOIN attempts a ON a.sid=p.sid AND a.finished IS NULL
                                WHERE p.sid=?''', (sid,)).fetchone()
            if row:
                result = dict(row)
                if not approved(json.loads(result.pop('spec'))):
                    result.update(state='unconfirmed', due=None)
                return result

    def markers(self):
        if not self.path.exists():
            return {}
        with self.transaction(write=False) as db:
            rows = db.execute('SELECT sid,due,spec FROM plans WHERE due IS NOT NULL')
            return {row['sid']: row['due'] for row in rows if approved(json.loads(row['spec']))}

    def next_due(self):
        if not self.path.is_file():
            return None
        with self.transaction(write=False) as db:
            if db.execute('SELECT 1 FROM attempts WHERE finished IS NULL LIMIT 1').fetchone():
                return self.now()
            return db.execute('SELECT min(due) FROM plans').fetchone()[0]

    def notices(self):
        if not self.path.exists():
            return []
        with self.transaction(write=False) as db:
            if not db.execute('SELECT 1 FROM attempts WHERE finished IS NOT NULL AND NOT notified').fetchone():
                return []
        with self.transaction() as db:
            rows = db.execute('''SELECT id,sid,status FROM attempts WHERE finished IS NOT NULL AND NOT notified
                                 ORDER BY id LIMIT 10''').fetchall()
            db.executemany('UPDATE attempts SET notified=1 WHERE id=?', [(row['id'],) for row in rows])
            return [dict(r) for r in rows]

    def change(self, sid, action, expected, spec=None):
        with self.transaction() as db:
            plan = db.execute('SELECT * FROM plans WHERE sid=?', (sid,)).fetchone()
            require((plan['revision'] if plan else None) == expected, '计划已变更，请刷新后重试')
            if action == 'pause':
                self.pause(db, sid)
                return
            active = db.execute('SELECT 1 FROM attempts WHERE sid=? AND finished IS NULL', (sid,)).fetchone()
            require(not active, '当前计划正在执行')
            if action == 'save':
                due = spec['at'] if spec['kind'] == 'once' else self.now() + spec['interval']
                require(due > self.now(), '请选择未来的时间')
                db.execute("""INSERT INTO plans(sid,revision,spec,due,trigger,state) VALUES(?,?,?,?,?,'waiting')
                              ON CONFLICT(sid) DO UPDATE SET revision=excluded.revision,spec=excluded.spec,
                              due=excluded.due,trigger=excluded.trigger,reason='',state='waiting'""",
                           (sid, revision(), json.dumps(spec), due, spec['kind']))
            elif action == 'delete' and plan:
                db.execute('DELETE FROM plans WHERE sid=?', (sid,))
            elif action == 'run' and plan:
                self.enqueue(db, plan, 'manual')
            else:
                raise ValueError('操作无效')

    def pause(self, db, sid):
        db.execute("UPDATE plans SET revision=?,state='paused',due=NULL,reason='' WHERE sid=?", (revision(), sid))
        db.execute('''UPDATE attempts SET stop=1 WHERE sid=? AND finished IS NULL''', (sid,))
        db.execute("""UPDATE attempts SET status='skip',finished=?,notified=1
                      WHERE sid=? AND status IN ('queued','start')""", (self.now(), sid))

    def revoke(self, sid):
        if self.path.exists():
            with self.transaction() as db:
                self.pause(db, sid)

    def enqueue(self, db, plan, kind):
        token = revision()
        # Manual claims reserve the conversation, not its deadline. A busy rejection can still use that deadline.
        due = plan['due'] if kind == 'manual' else None
        db.execute("UPDATE plans SET revision=?,due=?,state='active' WHERE sid=?", (token, due, plan['sid']))
        db.execute("INSERT INTO attempts(sid,revision,kind,queued,status) VALUES(?,?,?,?,'queued')",
                   (plan['sid'], token, kind, self.now()))

    def recover(self):
        # The new dispatcher holds the worker gate exclusively: even a late starter cannot send now.
        with self.transaction() as db:
            for row in db.execute("SELECT id FROM attempts WHERE finished IS NULL AND status != 'queued'").fetchall():
                self.end(db, row['id'], 'interrupted')

    def dispatch(self, busy, workers=()):
        now, picked = self.now(), []
        with self.transaction() as db:
            # Consume the one pending deadline, not a backlog of missed polls.
            for plan in db.execute("SELECT * FROM plans WHERE state='waiting' AND due<=? ORDER BY due",
                                   (now,)).fetchall():
                self.enqueue(db, plan, plan['trigger'])
            rows = db.execute('''SELECT a.*,p.spec FROM attempts a JOIN plans p USING(sid)
                                 WHERE finished IS NULL ORDER BY a.id''').fetchall()
            taken = []
            for row in rows:
                if row['status'] == 'queued':
                    continue
                if row['status'] == 'start':
                    stale = not 0 <= now - row['started'] <= GRACE
                else:
                    stale = row['id'] not in workers
                if stale:
                    self.end(db, row['id'], 'interrupted')
                else:
                    taken.append(json.loads(row['spec']))
            for row in rows:
                if row['status'] != 'queued':
                    continue
                spec, rid = json.loads(row['spec']), row['id']
                used = db.execute('SELECT calls FROM debits WHERE sid=? AND day=?',
                                  (row['sid'], now // 86400)).fetchone()
                if not approved(spec):
                    self.end(db, rid, 'authorize')
                elif used and used[0] >= self.budget:
                    self.end(db, rid, 'budget')
                elif not 0 <= now - row['queued'] <= 600:
                    self.end(db, rid, 'busy')
                elif any(conflict(spec, other) for other in taken) or busy(spec):
                    if spec['skip']:
                        self.end(db, rid, 'busy')
                elif len(taken) < CONCURRENCY:
                    db.execute("UPDATE attempts SET status='start',started=? WHERE id=?", (now, rid))
                    taken.append(spec)
                    picked.append(rid)
            self.waiting = bool(db.execute("SELECT 1 FROM attempts WHERE status='queued'").fetchone())
        return picked

    def begin(self, rid):
        with self.transaction() as db:
            row = db.execute('''SELECT spec,started FROM attempts JOIN plans USING(sid)
                                WHERE id=? AND status='start' ''', (rid,)).fetchone()
            if row and 0 <= self.now() - row['started'] <= GRACE:
                spec = json.loads(row['spec'])
                if not approved(spec):
                    self.end(db, rid, 'authorize')
                    return
                db.execute("UPDATE attempts SET status='running' WHERE id=?", (rid,))
                return spec

    def stopped(self, rid):
        with self.transaction(write=False) as db:
            return not db.execute('SELECT 1 FROM attempts WHERE id=? AND NOT stop AND finished IS NULL',
                                  (rid,)).fetchone()

    def charge(self, rid):
        with self.transaction() as db:
            row = db.execute("SELECT sid FROM attempts WHERE id=? AND status='running'", (rid,)).fetchone()
            if not row:
                return False
            updated = db.execute('''INSERT INTO debits VALUES (?,?,1) ON CONFLICT(sid,day)
                                    DO UPDATE SET calls=calls+1 WHERE calls<?''',
                                 (row['sid'], self.now() // 86400, self.budget))
            if updated.rowcount:
                db.execute('UPDATE attempts SET calls=calls+1 WHERE id=?', (rid,))
                return True
            return False

    def end(self, db, rid, status, reply=''):
        row = db.execute('''SELECT a.*,p.spec,p.revision AS current,p.due,p.trigger,p.reason AS previous
                            FROM attempts a JOIN plans p USING(sid)
                            WHERE id=? AND finished IS NULL''', (rid,)).fetchone()
        if not row:
            return
        now, spec = self.now(), json.loads(row['spec'])
        due, trigger, reason = None, row['kind'], ''
        if row['revision'] == row['current']:
            if status == 'busy' and not spec['skip'] and 0 <= now - row['queued'] < 600:
                db.execute("UPDATE attempts SET status='queued',started=NULL WHERE id=?", (rid,))
                return
            if status == 'busy' and trigger == 'manual' and row['due'] is not None:
                due, trigger, reason = row['due'], row['trigger'], row['previous']
            elif status == 'busy' and trigger == 'delay':
                due = now + spec.get('next_interval', spec.get('interval'))
            elif status == 'success' and spec['auto']:
                status, due, reason = decision(reply, now)
                trigger = 'once'
                if status == 'delay':
                    spec['next_interval'] = due - now
                    trigger, status = 'delay', 'wake'
            state = 'waiting' if due else 'complete' if status in ('complete', 'success') else 'paused'
            db.execute('UPDATE plans SET revision=?,due=?,trigger=?,state=?,reason=?,spec=? WHERE sid=?',
                       (revision(), due, trigger, state, reason, json.dumps(spec), row['sid']))
        silent = status in ('busy', 'skip', 'stopped')
        db.execute('''UPDATE attempts SET finished=?,status=?,reason=?,notified=? WHERE id=?''',
                   (now, status, reason, int(silent), rid))
        # Repeated busy skips should not grow the history forever.
        db.execute('''DELETE FROM attempts WHERE sid=? AND status='busy' AND id <
                      (SELECT id FROM attempts WHERE sid=? ORDER BY id DESC LIMIT 1 OFFSET 99)''',
                   (row['sid'], row['sid']))

    def finish(self, rid, status, reply=''):
        with self.transaction() as db:
            self.end(db, rid, status, reply)
