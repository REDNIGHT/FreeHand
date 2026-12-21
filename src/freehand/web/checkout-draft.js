// A proposal belongs to one new-conversation page, never to a controller or to the project on disk.
window.freehandCheckoutDraft = ({ tr, button, get, bar, suggestBranch, shareOptions, trustShare }) => {
  const panel = el('section');
  panel.id = 'checkout-draft';
  panel.hidden = true;
  $('composer-tools').after(panel);
  const lock = button('draft-lock', '');
  let page;
  const current = p => page === p && !view.session && p.load === sessionLoad && p.cwd === view.cwd;
  const creating = action => ['isolate', 'new', 'share'].includes(action);
  const targetKey = cwd => `freehand.mergeTarget:${cwd}`;
  const mainLabel = () => tr('Mainline', '主线');
  const none = () => tr('None', '不指定');
  const treeLabel = hg => hg ? 'Hg Share' : tr('Worktrees', '工作树');
  const branchLabel = hg => hg ? tr('Branches & bookmarks', '分支与书签') : tr('Branches', '分支');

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
    search.oninput = () => draw(p);
    return { box, search, list };
  }

  function fill(col, rows) {
    const q = col.search.value.trim().toLowerCase();
    col.list.style.setProperty('--rows', Math.max(1, Math.min(7, rows.length)));
    const active = col.list.contains(document.activeElement) && document.activeElement.dataset.key;
    const items = [];
    for (const row of rows) {
      if (!row.match.toLowerCase().includes(q)) continue;
      const b = button('draft-option', row.title);
      b.dataset.key = row.key;
      b.tabIndex = -1;
      b.setAttribute('aria-pressed', String(row.selected));
      b.setAttribute('aria-label', [row.title, row.tags].filter(Boolean).join(' · '));
      b.disabled = !!row.disabled;
      if (row.glyph) b.append(icon(row.glyph));
      b.append(el('bdi', 'raw', row.name));
      if (row.tags) b.append(el('small', row.busy ? 'running' : '', row.tags));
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
    p.tree = tree;
    p.plan = { action: 'use', ...plan };
    // Keep the other column's query unless it hides the newly linked selection.
    const linked = p.plan.branch || tree.branch || '';
    if (![tree.path, tree.branch, tree.bookmark].join(' ').toLowerCase().includes(p.left.search.value.toLowerCase())) {
      p.left.search.value = '';
    }
    if (![linked, tree.bookmark].join(' ').toLowerCase().includes(p.right.search.value.toLowerCase())) {
      p.right.search.value = '';
    }
    draw(p);
    for (const col of [p.left, p.right]) {
      col.list.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest' });
    }
  }

  async function gitBranch(p, name, fresh = false) {
    const tree = p.tree;
    const action = await choose(name, tr('Where should this conversation work?', '在哪里工作？'), [
      { value: fresh ? 'new' : 'isolate', label: tr('Separate worktree (recommended)', '独立工作树（推荐）'),
        detail: tr('Create on first send', '首发时创建，不影响当前目录') },
      { value: fresh ? 'create' : 'switch', label: tr('Switch in this folder', '在所选目录切换分支'),
        detail: tree.path },
    ]);
    if (action) select(p, tree, { action, branch: name, head: fresh ? undefined : p.data.heads[name] });
  }

  async function addGit(p, separate) {
    const name = await askText(separate ? tr('New worktree', '新建工作树') : tr('New branch', '新建分支'),
      tr('New branch from ', '新分支起点：') + (p.tree.branch || 'HEAD'), suggestBranch(),
      { action: tr('Choose', '选择') });
    if (!name || !current(p)) return;
    if (p.names.includes(name)) return toast(tr('Branch already exists', '分支已存在'));
    if (separate) select(p, p.tree, { action: 'new', branch: name });
    else await gitBranch(p, name, true);
  }

  function gitRows(p, branch, target) {
    const bound = new Map(p.data.worktrees.map(w => [w.branch, w]));
    // Unborn branches and proposed names have no local ref yet.
    const names = branch && !p.names.includes(branch) ? [branch, ...p.names] : p.names;
    return names.map(name => {
      const tree = bound.get(name);
      const tags = [name === p.tree.branch && tr('Current', '当前'), name === target && mainLabel(),
        tree && tr('Bound', '已绑定')].filter(Boolean).join(' · ');
      return { name, key: name, title: name, match: name, tags, selected: name === branch,
        disabled: tree && !tree.identity,
        select: () => tree ? select(p, tree) : gitBranch(p, name, !p.names.includes(name)) };
    });
  }

  function hgRows(p) {
    const tree = p.tree, rows = [];
    const add = (name, bookmark, node, closed) => {
      const active = name === (bookmark ? tree.bookmark : tree.branch);
      const selected = p.plan.action === 'update' ? name === p.plan.branch && bookmark === p.plan.isBookmark
        : active && p.plan.action === 'use';
      rows.push({ name, key: `${bookmark}:${name}`, title: name, match: name, selected,
        tags: active ? tr('Current', '当前') : closed ? tr('Closed', '已关闭') : '',
        glyph: bookmark ? 'bookmark' : 'gitbranch', disabled: closed && !active,
        select: async () => {
          if (active) return select(p, tree);
          if (await confirmDialog(tr('Switch on first send?', '首发时切换？'), `${tree.path} → ${name}`,
              tr('Choose', '选择'))) {
            select(p, tree, { action: 'update', branch: name, head: node, isBookmark: bookmark });
          }
        } });
    };
    for (const b of tree.refs?.bookmarks || []) add(b.bookmark, true, b.node);
    for (const b of tree.refs?.branches || []) add(b.branch, false, b.node, b.closed);
    if (tree.new_branch && !tree.refs?.branches.some(b => b.branch === tree.branch)) add(tree.branch, false, tree.node);
    return rows;
  }

  function targets(p, branch, target) {
    const label = mainLabel();
    const change = name => {
      if (!current(p)) return;
      p.target = name;
      draw(p);
      p.bottom.querySelector('[aria-pressed=true]')?.focus({ preventScroll: true });
    };
    const common = [...new Set([target, p.main, ...p.names])].filter(n => n && n !== branch).slice(0, 3);
    const buttons = [...common, ''].map(name => {
      const b = button('draft-target', name || none(), el('bdi', 'raw', name || none()));
      b.setAttribute('aria-pressed', String(name === target));
      b.onclick = () => change(name);
      return b;
    });
    const more = button('draft-more', tr('More branches', '更多分支'), tr('More', '更多'), icon('down'));
    more.setAttribute('aria-haspopup', 'dialog');
    more.onclick = () => {
      if (toggleMenuClosed(more)) return;
      closeMenus();
      bar.picker(more, label, p.names.filter(n => n !== branch).map(n => ({
        title: n, match: n, label: bar.refLabel(n), selected: n === target, run: () => change(n),
      })));
    };
    p.bottom.replaceChildren(icon('gitmerge'), el('strong', '', label), ...buttons, more);
  }

  function draw(p) {
    const { tree, plan, data, hg } = p;
    const pending = creating(plan.action);
    const branch = plan.branch || tree.branch || '';
    const target = p.target === branch ? '' : p.target;
    const main = tr('Main', '主工作树');
    const rows = data.worktrees.map(w => {
      const count = tr(`${w.count} chats`, `${w.count} 对话`);
      const status = w.busy ? tr('Running', '运行中') : tr('Idle', '空闲');
      return { key: w.path, name: baseName(w.path), title: w.path, selected: !pending && w === tree,
        match: [w.path, short(w.path), w.branch, w.bookmark].join(' '), busy: w.busy,
        tags: [w.main && main, count, status].filter(Boolean).join(' · '),
        disabled: !w.identity || w.error || (w.unregistered && !w.selectable && !w.needsTrust),
        select: () => select(p, w) };
    });
    fill(p.left, rows);
    fill(p.right, hg ? hgRows(p) : gitRows(p, branch, target));
    if (!hg) targets(p, branch, target);
    const path = tree.path === data.root ? data.cwd : tree.path;
    const where = pending ? tr('To create: ', '待新建：') + (hg ? 'Hg Share' : tr('worktree', '工作树'))
      : (tree.main ? tr('Directly in main worktree · ', '直接在主工作树工作 · ') : '') + path;
    let ref = branch || tr('Detached HEAD', '游离 HEAD');
    if (hg && tree.bookmark && plan.action === 'use') ref += ` · ${tree.bookmark}`;
    if (plan.action === 'share') {
      const start = plan.base === tree.node ? tree.branch : plan.base;
      ref = plan.branch ? `${start} · ${plan.branch}` : start;
    }
    if (['switch', 'update'].includes(plan.action)) ref += tr(' (switch on send)', '（首发时切换）');
    if (['new', 'create'].includes(plan.action)) ref += tr(' (new)', '（待新建）');
    const direction = hg ? ref : `${ref} → ${target || none()}`;
    p.hint.title = `${where} · ${direction}`;
    p.hint.replaceChildren(icon('folder'), el('bdi', 'raw', where), icon('gitbranch'), el('bdi', 'raw', direction));
    lock.setAttribute('aria-pressed', String(p.locked));
    lock.title = tr('Lock the branch for AI in this conversation', '仅锁定本对话的 AI 分支，不限制手动切换');
    lock.replaceChildren(window.freehandCheckoutLock?.icon(p.locked) || '', tr('Branch lock', '分支锁'));
  }

  function show(p) {
    const { data, hg } = p;
    const addTree = hg ? tr('New Share', '新建 Share') : tr('New worktree', '新建工作树');
    p.left = column(p, true, addTree, hg && !data.can_create ? null : async () => {
      if (!hg) return addGit(p, true);
      const options = await shareOptions(p.root);
      if (options) select(p, p.root, { ...options, action: 'share' });
    });
    p.right = column(p, false, tr('New branch', '新建分支'), hg ? null : () => addGit(p, false));
    const grid = el('div', 'draft-grid');
    grid.append(p.left.box, p.right.box);
    p.hint = el('div', 'draft-summary');
    p.hint.setAttribute('role', 'status');
    p.bottom = el('div', 'draft-targets');
    p.bottom.hidden = hg;
    $('composer-tools').prepend(lock);
    panel.replaceChildren(grid, p.bottom, p.hint);
    panel.hidden = false;
    draw(p);
  }

  async function load(p) {
    try {
      // openFolder first clears the previous session, then installs the new overview.
      if (view.opening) await view.opening;
      if (!current(p)) return;
      const data = await get('checkout-picker', { picker: 'draft' });
      if (!current(p) || !data.repo) return;
      p.data = data;
      p.hg = data.vcs === 'hg';
      p.locked = !view.newParent && data.locked;
      p.root = p.tree = data.worktrees.find(w => w.path === data.root);
      p.plan = { action: 'use' };
      p.names = Object.keys(data.heads || {});
      p.main = data.worktrees.find(w => w.main)?.branch;
      const saved = recall(targetKey(p.cwd), null);
      p.target = saved === '' || p.names.includes(saved) ? saved : p.names.includes(p.main) ? p.main : '';
      show(p);
    } catch (err) {
      if (!current(p)) return;
      p.error = err;
      const retry = button('draft-add', '', tr('Retry', '重试'));
      retry.onclick = () => sync(true);
      panel.replaceChildren(el('span', '', err.message), retry);
      panel.hidden = false;
    }
  }

  function sync(force = false) {
    if (!force && page && current(page)) return;
    lock.remove();
    panel.hidden = true;
    panel.replaceChildren();
    page = null;
    if (view.session || !view.cwd) return;
    page = { load: sessionLoad, cwd: view.cwd };
    page.ready = load(page);
  }
  lock.onclick = () => { page.locked = !page.locked; draw(page); };
  addEventListener('freehand-state', () => sync());
  new MutationObserver(() => {
    if (page?.tree && current(page)) show(page);
  }).observe(document.documentElement, { attributeFilter: ['lang'] });
  addEventListener('freehand-session-created', ({ detail: { worktree } }) => {
    if (worktree?.vcs === 'git' && page) keep(targetKey(page.cwd), page.target);
  });
  window.freehandNewSession = async firstSend => {
    sync();
    const p = page;
    if (!p) return {};
    await p.ready;
    if (!current(p)) return null;
    if (p.error) throw p.error;
    if (!p.data) return {};
    const { tree, plan, data } = p;
    if (!firstSend && (tree !== p.root || plan.action !== 'use')) {
      throw new Error(tr('Send a first message to use this checkout.', '请先发送首条消息以使用所选工作位置。'));
    }
    if (tree.needsTrust && (!await trustShare(tree) || !current(p))) return null;
    const target = p.target === (plan.branch || tree.branch) ? '' : p.target;
    return { worktree: { ...plan, vcs: data.vcs, cwd: data.cwd, path: tree.path, identity: tree.identity,
      expected: tree.branch, bookmark: tree.bookmark, node: tree.node, locked: p.locked, target } };
  };
  sync();
};
