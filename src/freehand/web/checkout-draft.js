// A proposal belongs to one new-conversation page, never to a controller or to the project on disk.
window.freehandCheckoutDraft = ({ tr, button, get, bar, trustShare }) => {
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
  const targetKey = p => `freehand.${p.hg ? 'hgTarget' : 'mergeTarget'}:${p.cwd}`;
  const mercurial = window.freehandHgDraft({ tr, button, select, current, get, draw, trustShare, ask });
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

  function column(p, trees) {
    const box = el('div', trees ? 'draft-trees' : 'draft-branches');
    const header = el('div', 'draft-header');
    const name = trees ? treeLabel(p.hg) : branchLabel(p.hg);
    header.append(el('strong', '', name));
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
    p.manualBranch = !!plan.action;
    if (!plan.action || tree !== p.tree) {
      delete p.edits.directory;
      p.fromParent = false;
    }
    delete p.edits.branch;
    p.tree = tree;
    p.plan = { action: 'use', ...plan };
    if (p.hg) mercurial.load(p, tree);
    reveal(p);
  }

  function reveal(p) {
    const { tree, plan, edits } = p;
    // Don't discard a filter while typing a new name with no matching row.
    const directory = edits.directory?.trim() ?? baseName(tree.path);
    const linked = edits.branch?.trim() ?? (p.hg ? Object.values(mercurial.location(p)).join(' ')
      : plan.branch || tree.branch || '');
    const match = [tree.path, tree.branch, tree.bookmark].join(' ').toLowerCase();
    if (directory === baseName(tree.path) && !match.includes(p.left.search.value.trim().toLowerCase())) {
      p.left.search.value = '';
    }
    if (edits.branch === undefined || (p.hg ? p.branches?.some(b => b.branch === linked) : p.names.includes(linked))) {
      if (!linked.toLowerCase().includes(p.right.search.value.trim().toLowerCase())) p.right.search.value = '';
    }
    draw(p);
    for (const col of [p.left, p.right]) {
      const selected = col.list.querySelectorAll('[aria-pressed=true]');
      const active = plan.isBookmark || plan.newBookmark || plan.action === 'deactivate';
      selected[active ? selected.length - 1 : 0]?.scrollIntoView({ block: 'nearest' });
    }
  }

  function gitRows(p, branch) {
    const bound = new Map(p.data.worktrees.map(w => [w.branch, w]));
    // Unborn branches have no local ref yet.
    const current = p.tree.branch;
    const names = current && !p.names.includes(current) ? [current, ...p.names] : p.names;
    return names.map(name => {
      const tree = bound.get(name);
      const tags = () => [name === p.tree.branch && tr('Current', '当前'),
        name === p.target && mainLabel(),
        tree && tr('Bound', '已绑定')].filter(Boolean).join(' · ');
      return { name, key: name, targetKey: name, title: name, match: name, tags, selected: name === branch,
        disabled: tree && !tree.identity,
        select: () => tree ? select(p, tree)
          : select(p, p.tree, { action: 'switch', branch: name, head: p.data.heads[name] }) };
    });
  }

  function setTarget(p, name) {
    const previous = p.target;
    p.target = name;
    p.right.labels?.get(previous)?.();
    p.right.labels?.get(name)?.();
    draw(p, 'target');
  }

  function targets(p, target) {
    const label = p.hg ? tr('Mainline branch', '主线分支') : mainLabel();
    const display = name => p.hgTargets?.get(name)?.label
      || (name && name === p.saved && p.savedLabel) || name || none();
    const bookmark = name => p.hgTargets?.get(name)?.ref.kind === 'bookmark' || (name === p.saved && p.savedLabel);
    const change = name => {
      if (!current(p)) return;
      delete p.edits.target;
      setTarget(p, name);
      p.bottom.querySelector('[aria-pressed=true]')?.focus({ preventScroll: true });
    };
    const common = [...new Set([target, p.main, ...p.names.slice(0, 4)])].filter(Boolean).slice(0, 3);
    const signature = JSON.stringify([target, common]);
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
      const choices = p.names.map(n => ({
        title: display(n), match: display(n), label: bar.refLabel(display(n), bookmark(n)),
        selected: n === target, run: () => change(n),
      }));
      if (p.hg) choices.push(...mercurial.folders(p, more));
      bar.picker(more, label, choices, { hg: p.hg });
    };
    p.bottom.replaceChildren(icon('gitmerge'), el('strong', '', label), ...buttons, more);
  }

  function drawTrees(p) {
    const { tree, data } = p;
    const selected = p.edits.directory === undefined || p.edits.directory.trim() === baseName(tree.path);
    const main = tr('Main', '主工作树');
    const rows = data.worktrees.map(w => {
      const users = data.occupancy[w.path]?.users;
      const busy = users?.some(u => u.running);
      const count = users && tr(`${users.length} chats`, `${users.length} 对话`);
      const status = busy ? tr('Running', '运行中') : tr('Idle', '空闲');
      const missing = data.invalidSnapshot ? snapshots.empty(data) : tr('Not refreshed', '尚未刷新');
      return { key: w.path, name: baseName(w.path), title: w.path, selected: selected && w === tree,
        match: [w.path, short(w.path), w.branch, w.bookmark].join(' '), busy, users,
        tags: [w.main && main, users ? `${count} · ${status}` : missing]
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
    p.data.invalidSnapshot = data.invalidSnapshot;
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
    const edited = p.edits.branch?.trim();
    const active = edited === undefined || (edited === p.tree.branch && !p.edits.directory);
    const rows = p.hg ? mercurial.rows(p, active ? mercurial.location(p) : { branch: edited })
      : gitRows(p, edited ?? p.plan.branch ?? p.tree.branch);
    fill(p.right, rows);
  }

  function typedTarget(p, value) {
    if (!value) return '';
    const matches = p.names.filter(n => (p.hgTargets?.get(n)?.label || n) === value);
    return matches.length === 1 ? matches[0] : null;
  }

  function edit(p, key, raw) {
    p.edits[key] = raw;
    const value = raw.trim();
    if (key === 'target') return setTarget(p, typedTarget(p, value));
    const trees = p.data.worktrees;
    const directory = key === 'directory';
    if (!directory) p.manualBranch = true;
    else if (p.manualBranch) p.edits.branch = p.fields.branch.value;
    const matches = trees.filter(w => directory ? baseName(w.path) === value
      : !p.hg && p.edits.directory === undefined && value && w.branch === value);
    p.plan = { action: 'use' };
    if (matches.length === 1 && matches[0].identity && !matches[0].error) {
      p.tree = matches[0];
      p.invalidTree = false;
      if (p.hg) mercurial.load(p, p.tree);
    }
    if (directory && !p.manualBranch) {
      if (matches.length) delete p.edits.branch;
      else {
        const source = p.fromParent ? p.data.child.source : p.tree;
        const branch = source.branch || '';
        const stem = baseName(source.path);
        p.edits.branch = value.startsWith(stem + '-') && branch ? branch + value.slice(stem.length)
          : branch.slice(0, branch.lastIndexOf('/') + 1) + value;
      }
    }
    reveal(p);
  }

  function status(field, state, reason) {
    const badge = field.nextElementSibling;
    badge.textContent = state === 'new' ? tr('New', '新建') : state === 'conflict' ? tr('Conflict', '冲突')
      : state === 'invalid' ? tr('Invalid', '无效') : '';
    field.parentNode.dataset.state = state;
    field.setAttribute('aria-invalid', String(!!reason));
    if (reason) field.title = reason;
    badge.title = reason || '';
  }

  function showStatus(p) {
    const { directory, branch, target } = p.fields;
    const name = directory.value.trim(), ref = branch.value.trim();
    const trees = p.data.worktrees;
    const matches = trees.filter(w => baseName(w.path) === name);
    const fresh = !matches.length;
    if (p.edits.directory !== undefined && (matches.length > 1 ||
        (p.fromParent && name === p.data.child.directory && !fresh))) {
      status(directory, 'conflict', tr('Worktree name in use.', '工作树名称已占用。'));
    } else if (fresh && (!/^[\p{L}\p{N}_.-][\p{L}\p{N}_. -]{0,99}$/u.test(name) || /\.$|^\.(git|hg)$/i.test(name))) {
      status(directory, 'invalid', tr('Choose a single directory name.', '请输入有效的单层目录名。'));
    } else status(directory, fresh ? 'new' : '');

    const bound = !p.hg && ref && trees.find(w => w.branch === ref);
    const exists = p.hg ? p.branches?.some(b => b.branch === ref && !b.closed) : p.names.includes(ref);
    if (bound && (fresh || bound !== p.tree)) {
      status(branch, 'conflict', tr(`Already checked out in ${bound.path}`, `分支已绑定到 ${bound.path}`));
    } else if (exists || (!fresh && (ref === p.tree.branch || p.edits.branch === undefined))) {
      status(branch, '');
    } else if (!p.hg && ref && p.names.some(n => n.startsWith(ref + '/') || ref.startsWith(n + '/'))) {
      status(branch, 'conflict', tr('Conflicting branch path.', '与已有分支路径冲突。'));
    } else if (p.hg && (p.branches?.some(b => b.branch === ref) ||
        (!fresh && p.tree.refs?.bookmarks.some(b => b.bookmark === ref)))) {
      status(branch, 'conflict', tr('Name already in use.', '已有同名分支或书签。'));
    } else {
      const valid = p.hg ? /^[\p{L}\p{N}_][\p{L}\p{N}_. /-]{0,79}$/u.test(ref) && !/^(\d+|tip|null|wdir)$/.test(ref)
        : ref && ref.length <= 200 && !/^-|^HEAD$|[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{|\/\//.test(ref)
          && !/(^|\/)\.|\.lock(\/|$)|[./]$|^\//.test(ref);
      if (valid) status(branch, 'new');
      else status(branch, 'invalid', tr('Invalid branch name.', '分支名称无效。'));
    }
    if (p.target === null) status(target, 'invalid', tr('Choose an existing mainline.', '请选择已有主线。'));
    else status(target, '');
  }

  function fields(p) {
    const box = el('div', 'draft-summary');
    p.fields = {};
    for (const [key, glyph, title] of [
      ['directory', 'folder', tr('Worktree', '工作树')],
      ['branch', 'gitbranch', tr('Branch', '分支')],
      ['target', 'gitmerge', mainLabel()],
    ]) {
      const label = el('label');
      const field = el('input');
      field.name = key;
      field.setAttribute('aria-label', title);
      field.placeholder = key === 'target' ? none() : title;
      field.autocomplete = 'off';
      field.spellcheck = false;
      field.oninput = () => edit(p, key, field.value);
      p.fields[key] = field;
      label.append(icon(glyph), field, el('small'));
      box.append(label);
    }
    return box;
  }

  function draw(p, change = 'selection') {
    const { tree, plan, hg } = p;
    const chosen = hg ? mercurial.location(p) : null;
    const branch = hg ? chosen.branch : plan.branch || tree.branch || '';
    const target = p.target;
    if (change === 'selection') drawTrees(p);
    if (change !== 'target') {
      if (hg) {
        p.addBookmark.disabled = tree.rev < 0 || !tree.refs;
        p.addBookmark.title = tree.rev < 0
          ? tr('Make a first commit before creating a bookmark.', '请先完成首次提交，再新建书签。') : mercurial.title();
      }
      drawBranches(p);
    }
    targets(p, target);
    const saved = hg && target && target === p.saved && p.savedLabel;
    const defaults = { directory: baseName(tree.path), branch,
      target: p.hgTargets?.get(target)?.label || saved || target || '' };
    for (const [key, field] of Object.entries(p.fields)) {
      const value = p.edits[key] ?? defaults[key];
      if (field.value !== value) field.value = value;
      field.title = key === 'directory' && value === defaults.directory ? tree.path : value;
    }
    showStatus(p);
    const mark = chosen?.bookmark && !p.edits.branch && !p.edits.directory ? chosen.bookmark : '';
    p.hint.title = [p.fields.directory.value, p.fields.branch.value, mark].filter(Boolean).join(' · ')
      + ` → ${p.fields.target.value || none()}`;
  }

  function detach(p) {
    if (panel.contains(view.menuFrom)) closeMenus();
    p?.unwatch?.();
    panel.replaceChildren();
  }

  function show(p) {
    detach(p);
    const { data, hg } = p;
    p.left = column(p, true);
    snapshots.controls(p.left.header, data);
    p.unwatch = snapshots.watch(p.left.box, data, next => {
      if (current(p)) applySnapshot(p, next);
    });
    p.right = column(p, false);
    if (hg) {
      const label = mercurial.title();
      p.addBookmark = button('draft-add', label, '＋', icon('bookmark'), el('span', '', label));
      p.addBookmark.onclick = guard(() => ask(p, mercurial.add, p));
      p.right.header.append(p.addBookmark);
    }
    const grid = el('div', 'draft-grid');
    grid.append(p.left.box, p.right.box);
    p.hint = fields(p);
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
      const query = view.newParent ? { parent: view.newParent } : {};
      const data = await get('worktree-snapshot', query, p.controller.signal);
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
      let saved = recall(targetKey(p), null);
      p.edits = {};
      if (data.child?.source) {
        const { directory, branch, target } = data.child;
        p.edits = { directory, branch };
        p.fromParent = true;
        saved = p.hg && target ? mercurial.branchKey(target) : target;
      }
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
    if (view.session || view.projectView || !view.cwd) return;
    page = { load: sessionLoad, cwd: view.cwd, controller: new AbortController() };
    page.ready = load(page);
  }
  addEventListener('freehand-state', () => sync());
  new MutationObserver(() => {
    if (page?.tree && current(page)) show(page);
    if (page?.init && current(page)) init.show(page);
  }).observe(document.documentElement, { attributeFilter: ['lang'] });
  addEventListener('freehand-session-created', ({ detail: { worktree } }) => {
    if (worktree && page) keep(targetKey(page), page.submittedTarget);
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
    const { data, fields, hg } = p;
    let { tree, plan } = p;
    const directory = fields.directory.value.trim();
    if (!directory) throw new Error(tr('Name the worktree.', '请填写工作树名称。'));
    const changed = directory !== baseName(tree.path);
    if (!firstSend && (changed || tree !== p.root || plan.action !== 'use' || p.edits.branch !== undefined)) {
      throw new Error(tr('Send a first message to use this checkout.', '请先发送首条消息以使用所选工作位置。'));
    }
    let creating = p.fromParent && directory === data.child.directory;
    if (changed && !creating) {
      let matches = data.worktrees.filter(w => baseName(w.path) === directory);
      if (!matches.length) {
        // The manual snapshot may not include a folder typed by name. Never create over an existing checkout.
        const live = await get('checkout-picker', { picker: 'draft' }, p.controller.signal);
        if (!current(p)) return null;
        matches = live.worktrees.filter(w => baseName(w.path) === directory);
      }
      if (matches.length > 1) throw new Error(tr('Select a worktree from the list.', '有同名工作树，请从列表选择。'));
      creating = !matches.length;
      if (!creating) tree = matches[0];
    }
    if (tree.needsTrust && (!await ask(p, trustShare, tree) || !current(p))) return null;
    if (hg) {
      await mercurial.ready(p, p.tree);
      if (!current(p) || plan !== p.plan) return null;
      if (tree !== p.tree) await mercurial.read(p, tree);
      if (!current(p)) return null;
      if (tree.failed) throw new Error(tree.failed);
    }
    const branch = fields.branch.value.trim();
    if (changed || p.edits.branch !== undefined) {
      if (!branch) throw new Error(tr('Name the branch.', '请填写分支名称。'));
      const head = hg ? p.branches.find(b => !b.closed && b.branch === branch)?.node
        : p.names.includes(branch) ? data.heads[branch] : undefined;
      if (creating) {
        if (p.fromParent) tree = data.child.source;
        plan = { action: 'worktree', directory, branch, fromParent: p.fromParent,
          head: hg && tree.branch === branch ? undefined : head };
      } else if (branch === tree.branch) plan = { action: 'use' };
      else if (head) plan = { action: hg ? 'update' : 'switch', branch, head };
      else plan = { action: 'branch', branch };
    }
    const key = p.target;
    if (key === null) throw new Error(tr('Choose an existing mainline.', '请选择已有主线。'));
    p.submittedTarget = key;
    const target = hg ? p.hgTargets.get(key)?.ref || '' : key;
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
