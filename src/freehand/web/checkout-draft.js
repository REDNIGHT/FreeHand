// A proposal belongs to one new-conversation page, never to a controller or to the project on disk.
window.freehandCheckoutDraft = ({ tr, button, get, bar, suggestBranch, shareOptions, gitOptions, trustShare }) => {
  const snapshots = window.freehandWorktrees;
  const panel = el('section');
  panel.id = 'checkout-draft';
  panel.hidden = true;
  $('composer-tools').after(panel);
  let page;
  const current = p => page === p && !view.session && p.load === sessionLoad && p.cwd === view.cwd;
  const init = window.freehandProjectInit({ tr, button, current, reload() {
    sync(true);
    window.freehandPanels.refresh({ pr: false, initial: true });
  } });
  const creating = action => ['isolate', 'new', 'share'].includes(action);
  const targetKey = p => `freehand.${p.hg ? 'hgTarget' : 'mergeTarget'}:${p.cwd}`;
  const mercurial = window.freehandHgDraft({ tr, button, select, suggestBranch,
    current, get, draw, trustShare, ask });
  const mainLabel = () => tr('Mainline', '主线');
  const none = () => tr('No mainline', '无主线');
  const treeLabel = hg => hg ? 'Hg Share' : tr('Worktrees', '工作树');
  const branchLabel = hg => hg ? tr('Branches & bookmarks', '分支与书签') : tr('Branches', '分支');

  async function ask(p, open, ...args) {
    const previous = dialogResolve;
    const result = open(...args);
    const owner = dialogResolve;
    if (owner && owner !== previous) p.dismiss = owner;
    try { return await result; }
    finally { if (p.dismiss === owner) p.dismiss = null; }
  }

  function column(p, trees, addLabel, add) {
    const box = el('div', trees ? 'draft-trees' : 'draft-branches');
    const header = el('div', 'draft-header');
    const name = trees ? treeLabel(p.hg) : branchLabel(p.hg);
    header.append(el('strong', '', name));
    if (add) {
      const plus = button('draft-add', addLabel, '＋', el('span', '', addLabel));
      plus.onclick = guard(add);
      header.append(plus);
    }
    const search = el('input');
    search.type = 'search';
    search.placeholder = tr(`Search ${name.toLowerCase()}`, `搜索${name}`);
    search.setAttribute('aria-label', search.placeholder);
    search.autocomplete = 'off';
    const list = el('div', 'draft-list');
    list.setAttribute('role', 'group');
    list.setAttribute('aria-label', name);
    bar.listKeys(box, search, list);
    box.append(header, search, list);
    search.oninput = () => trees ? drawTrees(p) : drawBranches(p);
    return { box, header, search, list };
  }

  function labelRow(b, row) {
    const tags = typeof row.tags === 'function' ? row.tags() : row.tags;
    b.setAttribute('aria-label', [row.title, tags].filter(Boolean).join(' · '));
    const tag = b.querySelector('small');
    if (!tags) return tag?.remove();
    const text = tag || el('small');
    text.textContent = tags;
    if (row.users) text.title = row.users.map(u => u.title).join("\n");
    text.classList.toggle('running', !!row.busy);
    if (!tag) b.querySelector('bdi').after(text);
  }

  function fill(col, rows) {
    const q = col.search.value.trim().toLowerCase();
    col.list.style.setProperty('--rows', Math.max(1, Math.min(7, rows.length)));
    const active = col.list.contains(document.activeElement) && document.activeElement.dataset.key;
    const items = [];
    col.labels = new Map();
    for (const row of rows) {
      if (!row.match.toLowerCase().includes(q)) continue;
      const b = button('draft-option', row.title);
      b.dataset.key = row.key;
      b.tabIndex = -1;
      b.setAttribute('aria-pressed', String(row.selected));
      b.disabled = !!row.disabled;
      if (row.glyph) b.append(icon(row.glyph));
      b.append(el('bdi', 'raw', row.name));
      labelRow(b, row);
      if (row.targetKey) col.labels.set(row.targetKey, () => labelRow(b, row));
      if (row.selected) b.append(icon('check'));
      b.onclick = guard(row.select);
      items.push(b);
    }
    col.list.replaceChildren(...items);
    if (!items.length) col.list.append(el('p', '', tr('No matches', '没有匹配项')));
    if (active) (items.find(b => b.dataset.key === active) || col.search).focus({ preventScroll: true });
  }

  function select(p, tree, plan = {}) {
    if (!current(p)) return;
    p.invalidTree = false;
    if (!creating(plan.action) && (tree !== p.tree || !plan.action)) p.explicitTree = true;
    p.tree = tree;
    p.plan = { action: 'use', ...plan };
    if (p.hg) mercurial.load(p, tree);
    // Keep the other column's query unless it hides the newly linked selection.
    const linked = p.hg ? Object.values(mercurial.location(p)).join(' ') : p.plan.branch || tree.branch || '';
    if (![tree.path, tree.branch, tree.bookmark].join(' ').toLowerCase().includes(p.left.search.value.toLowerCase())) {
      p.left.search.value = '';
    }
    if (!linked.toLowerCase().includes(p.right.search.value.toLowerCase())) {
      p.right.search.value = '';
    }
    draw(p);
    for (const col of [p.left, p.right]) {
      const selected = col.list.querySelectorAll('[aria-pressed=true]');
      const active = plan.isBookmark || plan.newBookmark || plan.mode === 'bookmark' || plan.action === 'deactivate';
      selected[active ? selected.length - 1 : 0]?.scrollIntoView({ block: 'nearest' });
    }
  }

  async function gitBranch(p, name, fresh = false) {
    const tree = p.tree;
    const action = await ask(p, choose, name, tr('Where should this conversation work?', '在哪里工作？'), [
      { value: fresh ? 'new' : 'isolate', label: tr('Separate worktree (recommended)', '独立工作树（推荐）'),
        detail: tr('Create on first send', '首发时创建，不影响当前目录') },
      { value: fresh ? 'create' : 'switch', label: tr('Switch in this folder', '在所选目录切换分支'),
        detail: tree.path },
    ]);
    if (action) select(p, tree, { action, branch: name, head: fresh ? undefined : p.data.heads[name] });
  }

  async function addGit(p) {
    const name = await ask(p, askText, tr('New branch', '新建分支'),
      tr('New branch from ', '新分支起点：') + (p.tree.branch || 'HEAD'), suggestBranch(),
      { action: tr('Choose', '选择') });
    if (!name || !current(p)) return;
    if (p.names.includes(name)) return toast(tr('Branch already exists', '分支已存在'));
    await gitBranch(p, name, true);
  }

  function gitRows(p, branch) {
    const bound = new Map(p.data.worktrees.map(w => [w.branch, w]));
    // Unborn branches and proposed names have no local ref yet.
    const names = branch && !p.names.includes(branch) ? [branch, ...p.names] : p.names;
    return names.map(name => {
      const tree = bound.get(name);
      const tags = () => [name === p.tree.branch && tr('Current', '当前'),
        name !== branch && name === p.target && mainLabel(),
        tree && tr('Bound', '已绑定')].filter(Boolean).join(' · ');
      return { name, key: name, targetKey: name, title: name, match: name, tags, selected: name === branch,
        disabled: tree && !tree.identity,
        select: () => tree ? select(p, tree) : gitBranch(p, name, !p.names.includes(name)) };
    });
  }

  function targets(p, branch, target) {
    const label = p.hg ? tr('Mainline branch', '主线分支') : mainLabel();
    const display = name => p.hgTargets?.get(name)?.label
      || (name && name === p.saved && p.savedLabel) || name || none();
    const bookmark = name => p.hgTargets?.get(name)?.ref.kind === 'bookmark' || (name === p.saved && p.savedLabel);
    const change = name => {
      if (!current(p)) return;
      const previous = p.target;
      p.target = name;
      p.right.labels?.get(previous)?.();
      p.right.labels?.get(name)?.();
      draw(p, 'target');
      p.bottom.querySelector('[aria-pressed=true]')?.focus({ preventScroll: true });
    };
    const common = [...new Set([target, p.main, ...p.names.slice(0, 4)])].filter(n => n && n !== branch).slice(0, 3);
    const signature = JSON.stringify([branch, target, common]);
    if (p.bottom.signature === signature) return;
    p.bottom.signature = signature;
    const buttons = [...common, ''].map(name => {
      const b = button('draft-target', display(name), el('bdi', 'raw', display(name)));
      if (p.hg && name) b.prepend(icon(bookmark(name) ? 'bookmark' : 'gitbranch'));
      b.setAttribute('aria-pressed', String(name === target));
      b.onclick = () => change(name);
      return b;
    });
    const more = button('draft-more', tr('More branches', '更多分支'), tr('More', '更多'), icon('down'));
    more.setAttribute('aria-haspopup', 'dialog');
    more.onclick = () => {
      if (toggleMenuClosed(more)) return;
      closeMenus();
      const choices = p.names.filter(n => n !== branch).map(n => ({
        title: display(n), match: display(n), label: bar.refLabel(display(n), bookmark(n)),
        selected: n === target, run: () => change(n),
      }));
      if (p.hg) choices.push(...mercurial.folders(p, more));
      bar.picker(more, label, choices, { hg: p.hg });
    };
    p.bottom.replaceChildren(icon('gitmerge'), el('strong', '', label), ...buttons, more);
  }

  function drawTrees(p) {
    const { tree, data } = p, pending = creating(p.plan.action);
    const main = tr('Main', '主工作树');
    const rows = data.worktrees.map(w => {
      const users = data.occupancy[w.path]?.users;
      const busy = users?.some(u => u.running);
      const count = users && tr(`${users.length} chats`, `${users.length} 对话`);
      const status = busy ? tr('Running', '运行中') : tr('Idle', '空闲');
      return { key: w.path, name: baseName(w.path), title: w.path, selected: !pending && w === tree,
        match: [w.path, short(w.path), w.branch, w.bookmark].join(' '), busy, users,
        tags: [w.main && main, users ? `${count} · ${status}` : tr('Not refreshed', '尚未刷新')]
          .filter(Boolean).join(' · '),
        disabled: !w.identity || w.error || (w.unregistered && !w.selectable && !w.needsTrust),
        select: () => select(p, w) };
    });
    fill(p.left, rows);
  }

  function applySnapshot(p, data) {
    // Draft-only reference reads and choices never mutate the shared snapshot.
    const existing = new Map(p.data.worktrees.map(w => [w.path, w]));
    const visible = data.worktrees.filter(w => !w.bare && !w.prunable &&
      (w.path === data.root || !data.hidden?.includes(w.path)));
    const rows = visible.map(w => {
      const old = existing.get(w.path);
      if (!old || old.identity !== w.identity) return { ...w };
      const refs = p.hg && old.refs;
      const changed = refs && (old.node !== w.node || old.bookmark !== w.bookmark || old.branch !== w.branch);
      if (changed && (data.stage === 'done' || !data.stage)) {
        delete old.refs;
        old.failed = '';
      }
      if (refs && data.stage && data.stage !== 'done') return old;
      delete old.error;
      return Object.assign(old, w);
    });
    if (!rows.some(w => w.path === data.root)) rows.unshift(p.data.here);
    const recent = w => Math.max(0, ...(data.occupancy[w.path]?.users || []).map(u => u.updated));
    rows.sort((a, b) => Number(!!b.main) - Number(!!a.main) || recent(b) - recent(a));
    p.data.worktrees = rows;
    p.data.occupancy = data.occupancy;
    p.data.refreshed = data.refreshed;
    p.data.main = data.main;
    p.root = rows.find(w => w.path === data.root);
    if (!p.tree) p.tree = p.root;
    if (!rows.includes(p.tree)) {
      p.invalidTree = true;
      p.tree = p.root;
      p.plan = { action: 'use' };
    }
    if (p.left) {
      p.left.header.querySelector('.tree-refresh').title = snapshots.title(data);
      if (data.stage && data.stage !== 'done') return drawTrees(p);
      if (p.hg) {
        mercurial.load(p, p.root);
        mercurial.load(p, p.tree);
      } else p.main = rows.find(w => w.main)?.branch;
      draw(p);
    }
  }

  function drawBranches(p) {
    if (p.hg && !p.tree.refs) return mercurial.placeholder(p);
    const rows = p.hg ? mercurial.rows(p, mercurial.location(p)) : gitRows(p, p.plan.branch || p.tree.branch);
    fill(p.right, rows);
  }

  function draw(p, change = 'selection') {
    const { tree, plan, data, hg } = p;
    const pending = creating(plan.action);
    const chosen = hg ? mercurial.location(p) : null;
    const branch = hg ? chosen.branch : plan.branch || tree.branch || '';
    const target = !hg && p.target === branch ? '' : p.target;
    if (change === 'selection') drawTrees(p);
    if (change !== 'target') {
      const firstCommit = tr('Make a first commit before creating another checkout.', '请先完成首次提交，再新建工作位置。');
      for (const col of [p.left, p.right]) {
        const source = hg && col === p.left ? p.root : tree;
        const unborn = hg ? source.rev < 0 : /^0+$/.test(source.node);
        for (const b of col.header.querySelectorAll('.draft-add')) {
          b.disabled = unborn || (hg && !source.refs);
          b.title = unborn ? firstCommit : b.getAttribute('aria-label');
        }
      }
      drawBranches(p);
    }
    targets(p, hg ? null : branch, target);
    const path = tree.path === data.root ? data.cwd : tree.path;
    const where = pending ? tr('To create: ', '待新建：') + (plan.directory || (hg ? 'Hg Share' : tr('worktree', '工作树')))
      : (tree.main ? tr('Directly in main worktree · ', '直接在主工作树工作 · ') : '') + path;
    let ref = branch || (hg ? 'Hg Share' : tr('Detached HEAD', '游离 HEAD'));
    if (['switch', 'update'].includes(plan.action)) ref += tr(' (switch on send)', '（首发时切换）');
    if (plan.action === 'deactivate') ref += tr(' (deactivate on send)', '（首发时停用书签）');
    const fresh = tr(' (new)', '（待新建）');
    if (hg ? plan.newBranch || plan.mode === 'branch' : ['new', 'create'].includes(plan.action)) ref += fresh;
    const mark = chosen?.bookmark && (chosen.bookmark +
      (plan.newBookmark || plan.mode === 'bookmark' || plan.alsoBookmark ? fresh : ''));
    const saved = hg && target && target === p.saved && p.savedLabel;
    const direction = target === undefined ? '' : `→ ${p.hgTargets?.get(target)?.label || saved || target || none()}`;
    p.hint.title = [where, ref, mark].filter(Boolean).join(' · ') + ' ' + direction;
    p.hint.replaceChildren(icon('folder'), el('bdi', 'raw', where), icon('gitbranch'), el('bdi', 'raw', ref));
    if (mark) p.hint.append(icon('bookmark'), el('bdi', 'raw', mark));
    p.hint.append(el('bdi', 'raw', direction));
  }

  function detach(p) {
    if (panel.contains(view.menuFrom)) closeMenus();
    p?.unwatch?.();
    panel.replaceChildren();
  }

  function show(p) {
    detach(p);
    const { data, hg } = p;
    const addTree = hg ? tr('New Share', '新建 Share') : tr('New worktree', '新建工作树');
    p.left = column(p, true, addTree, hg && !data.can_create ? null : async () => {
      if (view.newParent) {
        if (p.naming) return;
        p.naming = true;
        try {
          const info = await get('checkout-picker', { picker: 'child-source', parent: view.newParent },
            p.controller.signal);
          if (!current(p) || dialog.open || view.sending) return;
          const tree = p.explicitTree ? p.tree : p.root;
          if (!tree.node) return toast(tr('Wait for the checkout to load.', '请等待工作目录加载完成。'));
          const options = await ask(p, window.freehandChildCheckout, { tr, button, p, tree, ...info });
          if (options) select(p, hg ? p.root : tree, options);
        } finally { p.naming = false; }
        return;
      }
      const tree = hg ? p.root : p.tree;
      const options = await ask(p, hg ? shareOptions : gitOptions, tree, null, p.data.worktrees, p.names);
      if (!options || !current(p)) return;
      if (!hg && p.names.includes(options.branch)) return toast(tr('Branch already exists', '分支已存在'));
      select(p, tree, options);
    });
    p.left.header.append(snapshots.control(data));
    p.unwatch = snapshots.watch(p.left.box, data, next => {
      if (current(p)) applySnapshot(p, next);
    });
    p.right = column(p, false, tr('New branch', '新建分支'), hg ? null : () => addGit(p));
    if (hg) {
      for (const mark of [false, true]) {
        const label = mark ? mercurial.title(true) : tr('New branch', '新建分支');
        const add = button('draft-add', mercurial.title(mark), '＋', icon(mark ? 'bookmark' : 'gitbranch'),
          el('span', '', label));
        add.onclick = guard(() => ask(p, mercurial.add, p, mark));
        p.right.header.append(add);
      }
    }
    const grid = el('div', 'draft-grid');
    grid.append(p.left.box, p.right.box);
    p.hint = el('div', 'draft-summary');
    p.hint.setAttribute('role', 'status');
    p.bottom = el('div', 'draft-targets');
    panel.replaceChildren(grid, p.bottom, p.hint);
    panel.hidden = false;
    draw(p);
  }

  async function load(p) {
    try {
      // openFolder first clears the previous session, then installs the new overview.
      if (view.opening) await view.opening;
      if (!current(p)) return;
      const data = await get('worktree-snapshot', {}, p.controller.signal);
      if (!current(p)) return;
      if (data.init) {
        p.init = data.init;
        return init.show(p);
      }
      if (!data.repo) return;
      p.data = data;
      p.hg = data.vcs === 'hg';
      applySnapshot(p, data);
      p.plan = { action: 'use' };
      p.names = Object.keys(data.heads || {});
      p.main = data.worktrees.find(w => w.main)?.branch;
      const saved = recall(targetKey(p), null);
      if (p.hg) {
        p.saved = saved;
        mercurial.targets(p);
        mercurial.load(p, p.root);
      } else p.target = saved === '' || p.names.includes(saved) ? saved : p.names.includes(p.main) ? p.main : '';
      show(p);
    } catch (err) {
      if (!current(p) || err.code === 'unlisted_project') return;
      p.error = err;
      const retry = button('draft-add', '', tr('Retry', '重试'));
      retry.onclick = () => sync(true);
      panel.replaceChildren(el('span', '', err.message), retry);
      panel.hidden = false;
    }
  }

  function sync(force = false) {
    if (!force && page && current(page)) return;
    const old = page;
    page = null;
    old?.controller.abort();
    old?.dismiss?.(null);
    init.reset();
    panel.hidden = true;
    detach(old);
    if (view.session || !view.cwd) return;
    page = { load: sessionLoad, cwd: view.cwd, controller: new AbortController() };
    page.ready = load(page);
  }
  addEventListener('freehand-state', () => sync());
  new MutationObserver(() => {
    if (page?.tree && current(page)) show(page);
    if (page?.init && current(page)) init.show(page);
  }).observe(document.documentElement, { attributeFilter: ['lang'] });
  addEventListener('freehand-session-created', ({ detail: { worktree } }) => {
    if (worktree && page) keep(targetKey(page), page.target);
  });
  window.freehandNewSession = async firstSend => {
    sync();
    const p = page;
    if (!p) return {};
    await p.ready;
    if (!current(p)) return null;
    if (p.error) throw p.error;
    if (p.creating) throw new Error(tr('Wait for initialization to finish.', '请等待初始化完成。'));
    if (!p.data) return {};
    if (p.invalidTree) throw new Error(tr('Select a worktree again.', '原工作树已变化，请重新选择。'));
    const { tree, plan, data } = p;
    if (!firstSend && (tree !== p.root || plan.action !== 'use')) {
      throw new Error(tr('Send a first message to use this checkout.', '请先发送首条消息以使用所选工作位置。'));
    }
    if (tree.needsTrust && (!await ask(p, trustShare, tree) || !current(p))) return null;
    if (p.hg) {
      await mercurial.ready(p, tree);
      if (!current(p) || tree !== p.tree || plan !== p.plan) return null;
    }
    const target = p.hg ? p.hgTargets.get(p.target)?.ref || ''
      : p.target === (plan.branch || tree.branch) ? '' : p.target;
    return { worktree: { ...plan, vcs: data.vcs, cwd: data.cwd, path: tree.path, identity: tree.identity,
      expected: tree.branch, bookmark: tree.bookmark, node: tree.node, target } };
  };
  sync();
  // Supply the automatic header read only. Explicit refreshes still consult the live repository.
  return async () => {
    const p = page;
    if (!p) return;
    await p.ready;
    if (!current(p) || !p.hg) return;
    await p.root.reading;
    if (!current(p)) return;
    const { branch, bookmark, node, rev, merging, new_branch, committed, failed } = p.root;
    const { repo, vcs, root, cwd } = p.data;
    return { repo, vcs, root, cwd, branch, bookmark, node, rev, merging, new_branch, committed, error: failed };
  };
};
