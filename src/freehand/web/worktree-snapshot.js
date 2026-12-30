// A snapshot is display data only. Project selection, actual bindings and mutations remain server checked.
window.freehandWorktrees = (() => {
  const { tr } = window.freehandI18n;
  const jobs = new Map();
  const channel = typeof BroadcastChannel === 'function' ? new BroadcastChannel('freehand-worktrees') : null;
  const empty = data => data.invalidSnapshot
    ? tr('Unreadable worktree snapshot. Click refresh.')
    : tr('No saved worktrees. Click refresh.');
  function title(data) {
    const label = tr('Refresh worktrees');
    return data.refreshed ? label + '\n' + tr('Last refresh: ')
      + new Date(data.refreshed * 1000).toLocaleString() : label;
  }
  function count(data, path) {
    const users = data.occupancy[path]?.users;
    const node = el('span', 'tree-count raw', users ? String(users.length) : '—');
    node.title = users ? users.map(u => u.title).join('\n') || tr('No conversations')
      : tr('Not refreshed');
    return node;
  }
  function busy(key, on) {
    for (const host of document.querySelectorAll('[data-tree-project]')) {
      if (host.dataset.treeProject !== key) continue;
      host.toggleAttribute('data-refreshing', on);
      for (const b of host.querySelectorAll('.tree-refresh, .hg-discover')) b.disabled = on;
    }
  }
  function notify(data) {
    for (const host of document.querySelectorAll('[data-tree-project]')) {
      if (host.dataset.treeProject === data.projectKey) host.onSnapshot?.(data);
    }
  }
  function removed(key, tree) {
    // The user may have reopened the tab while the deletion was in flight.
    for (const host of document.querySelectorAll('[data-tree-project]')) {
      if (host.dataset.treeProject === key) host.checkout?.removeRow(tree);
    }
    channel?.postMessage(key);
  }
  function watch(host, data, update) {
    host.dataset.treeProject = data.projectKey;
    host.onSnapshot = next => {
      const apply = () => update({ ...next, root: data.root, cwd: data.cwd,
        worktree: !!next.main && next.main !== data.root });
      if (host.snapshotPress) host.snapshotUpdate = apply;
      else apply();
    };
    if (host.matches('.workbench')) return; // Panel updates already guard a pressed row.
    host.onpointerdown = event => {
      if (!event.isPrimary || event.button || !event.target.closest('.other-tree, .draft-option')) return;
      host.snapshotPress?.abort();
      const hold = host.snapshotPress = new AbortController();
      const release = e => {
        if (e.pointerId != null && e.pointerId !== event.pointerId) return;
        hold.abort();
        setTimeout(() => {
          if (host.snapshotPress !== hold) return;
          host.snapshotPress = null;
          if (host.isConnected) host.snapshotUpdate?.();
          host.snapshotUpdate = null;
        });
      };
      for (const type of ['pointerup', 'pointercancel']) {
        window.addEventListener(type, release, { capture: true, signal: hold.signal });
      }
      window.addEventListener('blur', release, { signal: hold.signal });
    };
    return () => {
      host.snapshotPress?.abort();
      host.snapshotPress = host.snapshotUpdate = null;
      host.onpointerdown = host.onSnapshot = null;
      delete host.dataset.treeProject;
    };
  }
  async function run(source, discover) {
    const body = view.session ? { session: view.session, cwd: source.cwd } : { folder: source.cwd };
    const response = await fetch('/api/workbench/worktree-snapshot', { method: 'POST',
      headers: { ...window.freehandAuthHeaders(), 'Content-Type': 'application/json' },
      body: JSON.stringify({ ...body, discover, projectKey: source.projectKey }) });
    if (!response.ok) return readResponse(response);
    let buffer = '', data;
    for await (const chunk of response.body.pipeThrough(new TextDecoderStream())) {
      const lines = (buffer + chunk).split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        const part = JSON.parse(line);
        if (part.error) throw new Error(part.error);
        if (part.projectKey !== source.projectKey) throw new Error(tr('Project changed.'));
        if (part.stage === 'ref') {
          data = { ...data, worktrees: data.worktrees.map(w => w.path === part.row.path ? part.row : w) };
        } else data = part;
        notify(data);
        busy(data.projectKey, true);
      }
    }
    if (data?.stage !== 'done') throw new Error(tr('Worktree refresh interrupted.'));
    channel?.postMessage(data.projectKey);
  }
  function refresh(data, discover = false) {
    const key = data.projectKey;
    if (jobs.has(key)) return jobs.get(key);
    busy(key, true);
    const job = run(data, discover).catch(async err => {
      const restored = await api('/api/workbench/worktree-snapshot?' + new URLSearchParams(
        view.session ? {session: view.session, cwd: view.state?.cwd} : {folder: view.cwd})).catch(() => null);
      if (restored?.projectKey === key) notify(restored);
      throw err;
    }).finally(() => { jobs.delete(key); busy(key, false); });
    jobs.set(key, job);
    return job;
  }
  function controls(host, data) {
    function action(cls, label, glyph, discover) {
      const b = el('button', 'icon ' + cls);
      b.type = 'button';
      b.title = label;
      b.setAttribute('aria-label', label);
      b.disabled = jobs.has(data.projectKey);
      b.append(icon(glyph));
      b.onclick = guard(() => refresh(data, discover));
      host.append(b);
      return b;
    }
    const collect = data.vcs === 'hg' && action('hg-discover', tr('Collect worktrees'), 'inbox', true);
    const reload = action('tree-refresh', tr('Refresh worktrees'), 'refresh', false);
    reload.title = title(data);
    return { collect, reload };
  }
  if (channel) channel.onmessage = guard(async event => {
    const host = [...document.querySelectorAll('[data-tree-project]')].find(b => b.dataset.treeProject === event.data);
    if (!host || jobs.has(event.data)) return;
    const where = view.session ? { session: view.session, cwd: view.state.cwd } : { folder: view.cwd };
    const data = await api('/api/workbench/worktree-snapshot?' + new URLSearchParams(where));
    if (data.projectKey === event.data && !jobs.has(event.data)) notify(data);
  });
  return { watch, controls, empty, count, title, removed };
})();
