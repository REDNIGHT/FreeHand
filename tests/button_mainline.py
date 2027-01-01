"""Fixtures and request diagnostics for the opt-in F029 mainline group."""
from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from statistics import mean
import subprocess
import threading
import time

from freehand import hgflow, hgshares, session
from freehand.vcs import hg
from freehand.workbench import read_json


SIZES = (1, 10, 30)


def hg_sizes(client):
    root = client.hub.cwd
    hg(root, 'init')
    (root / 'code').write_text('initial\n')
    hg(root, 'add', 'code')
    hg(root, 'commit', '-m', 'initial')
    hg(root, 'bookmark', 'topic')
    hg(root, 'bookmark', '-i', 'release')
    # The source isn't a Share: even at size one the destination is a registered Share, not the default.
    paths = []
    for size in SIZES:
        while len(paths) < size:
            name = f'extra-{len(paths):02}' if paths else 'stable'
            path = root.parent / name
            hg(root, '--config', 'extensions.share=', 'share', str(root), str(path))
            hg(path, 'bookmark', name)
            session.set_trust(path, True)
            hgshares.operate(client.hub.workbench, root, {'action': 'worktree-register', 'path': str(path)})
            paths.append(path)
        assert set(read_json(hgshares.registry(root))) == set(map(str, paths))
        yield tuple(paths)


def full_menu(action, data):
    return action == 'checkout-picker' and data.get('picker') == 'targets' and data.get('summary') != '1'


class Access:
    """Count paths and commands separately: merely checking a Share can already hit its disk."""

    def __init__(self, source, paths):
        self.source = source
        self.paths = paths
        self.requests = 0
        self.response = None
        self.bookmarks = None
        self.bookmark_ms = None
        self.touched = set()
        self.checked = Counter()
        self.current = Counter()
        self.commands = Counter()

    @property
    def unrelated(self):
        visits = self.touched | self.checked.keys() | self.current.keys() | self.commands.keys()
        return sorted(visits - {self.source, self.paths[0]})

    @contextmanager
    def observe(self, patch, bench):
        # Scope the trace to the actual opening click. Never count session startup, selection or delayed replay.
        get = bench.get
        verified, current, run = hgshares.verified, hgflow.current, subprocess.run
        shares = set(self.paths)
        phase = self

        def menu(action, data):
            nonlocal phase
            # After the main candidates arrive, the picker explicitly asks all registered Shares for bookmarks.
            if action == 'checkout-picker' and data.get('picker') == 'hg-mainline-bookmarks':
                phase = self.bookmarks = Access(self.source, self.paths)
                start = time.perf_counter()
                try:
                    result = get(action, data)
                    self.bookmark_ms = (time.perf_counter() - start) * 1000
                    return result
                finally:
                    phase = self
            if not full_menu(action, data):
                return get(action, data)
            self.requests += 1
            self.response = get(action, data)
            return self.response

        def metadata(method):
            def visit(path, *args, **kwargs):
                # A marker-only lookup may not reach verified() or even start Mercurial.
                if path in shares:
                    phase.touched.add(path)
                elif path.parent in shares:
                    phase.touched.add(path.parent)
                elif path.parent.name == '.hg' and path.parent.parent in shares:
                    phase.touched.add(path.parent.parent)
                return method(path, *args, **kwargs)
            return visit

        def check(main, target, records):
            phase.checked[target] += 1
            return verified(main, target, records)

        def query(root):
            phase.current[root] += 1
            return current(root)

        def command(args, **kw):
            if args[0] == 'hg':
                phase.commands[Path(kw['cwd'])] += 1
            return run(args, **kw)

        with patch.context() as trace:
            trace.setattr(bench, 'get', menu)
            if self.paths:
                trace.setattr(Path, 'stat', metadata(Path.stat))
                trace.setattr(Path, 'open', metadata(Path.open))
                trace.setattr(hgshares, 'verified', check)
                trace.setattr(hgflow, 'current', query)
                trace.setattr(subprocess, 'run', command)
            yield self

    def describe(self):
        def counts(path):
            return f'{self.checked[path]}/{self.current[path]}/{self.commands[path]}'

        extra = ', '.join(f'{path.name}={counts(path)}' for path in self.unrelated) or '无'
        supplement = ''
        if self.bookmark_ms is not None:
            supplement = (f' 书签补读服务 {self.bookmark_ms:.1f} ms，'
                          f'访问 {len(self.bookmarks.touched)} 个 Share，hg 共 {self.bookmarks.commands.total()} 次。')
        return (f'- Hg {len(self.paths)}：完整请求 {self.requests}，当前={counts(self.source)}，stable={counts(self.paths[0])}，'
                f'无关 {len(self.unrelated)} 个（{extra}）；hg 共 {self.commands.total()} 次。'
                f'{"失败" if self.unrelated or not self.response else "通过"}{supplement}')


def slopes(series):
    averages = [mean(values) if values else None for values in series]
    if None in averages:
        return '有效样本不足'
    a, b, c = averages
    return f'1→10：{(b-a)/9:.1f}，10→30：{(c-b)/20:.1f} ms/Share'


@contextmanager
def delayed_menu(bench, response, patch):
    # Keep the HTTP connections real, but don't multiply a 30-Share scan by ten or depend on its speed.
    get = bench.get
    release = threading.Event()
    lock = threading.Lock()
    counts = dict(received=0, active=0, peak=0)

    def slow(action, data):
        if not full_menu(action, data):
            return get(action, data)
        with lock:
            counts['received'] += 1
            counts['active'] += 1
            counts['peak'] = max(counts['peak'], counts['active'])
        try:
            assert release.wait(20)
            time.sleep(.25)
            return response
        finally:
            with lock:
                counts['active'] -= 1

    with patch.context() as delay:
        delay.setattr(bench, 'get', slow)
        try:
            yield release, counts
        finally:
            release.set()


# Record the pre-click menu state, not just parity: ten clicks while pending aren't five open/close pairs.
WATCH = """(() => {
  const b = window.burst = {clicks: [], sent: 0, pending: 0, peak: 0, errors: 0};
  window.addEventListener('click', e => {
    if (e.isTrusted && e.target.closest('.merge-target')) b.clicks.push(!!document.querySelector('.targets-menu'));
  }, true);
  const fetch = window.fetch;
  window.fetch = async (input, ...rest) => {
    const u = new URL(input.url || input, location.href);
    if (!u.pathname.endsWith('/checkout-picker') || u.searchParams.get('picker') !== 'targets'
        || u.searchParams.get('summary') === '1') return fetch(input, ...rest);
    b.sent++;
    b.peak = Math.max(b.peak, ++b.pending);
    try {
      const response = await fetch(input, ...rest);
      if (!response.ok) b.errors++;
      return response;
    } catch (e) { b.errors++; throw e; }
    finally { b.pending--; }
  };
})()"""


def burst_result(b, server, opened):
    clicks = b['clicks']
    ok = (len(clicks) == 10 and opened != clicks[-1] and not b['pending'] and not b['errors']
          and b['sent'] == server['received'] == 1 and not server['active'])
    state = '打开' if opened else '关闭'
    text = (f"命中 {len(clicks)}/10（关闭点击 {sum(clicks)}），fetch {b['sent']}，峰值 {b['peak']}，"
            f"服务收到 {server['received']}，峰值 {server['peak']}，未完成 {b['pending']}，"
            f"请求错误 {b['errors']}，最终{state}（{'正常' if ok else '异常'}）")
    return text, ok
