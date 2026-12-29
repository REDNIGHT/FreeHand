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
  const prefixes = window.freehandBranchPrefix({ tr, button });
  const mercurial = window.freehandHgDraft({ tr, button, select, current, get, draw, trustShare, ask });
  const mainLabel = () => tr('Mainline', '主线');
  const none = () => tr('No mainline', '无主线');
  const treeLabel = hg => hg ? 'Hg Share' : tr('Worktrees', '工作树');

  async function ask(p, open, ...args) {
    const previous = dialogResolve;
    const result = open(...args);
    const owner = dialogResolve;
    if (owner && owner !== previous) p.dismiss = owner;
    try { return await result; }
    finally { if (p.dismiss === owner) p.dismiss = null; }
  }

  function treeName(p, tree) {
    const path = tree.path.replaceAll('\\', '/');
    const base = p.data.worktreeBase + '/';
    return path.startsWith(base) ? path.slice(base.length) : baseName(tree.path);
  }

  function treeList(p) {
    const box = el('div', 'draft-trees');
    const header = el('div', 'draft-header');
    const name = treeLabel(p.hg);
    header.append(el('strong', '', name));
    const list = el('div', 'draft-list');
    list.setAttribute('role', 'group');
    list.setAttribute('aria-label', name);
    box.append(header, list);
    return { box, header, list };
  }

  function select(p, tree, plan = {}) {
    if (!current(p)) return;
    p.invalidTree = false;
    p.manualBranch = false;
    if (!plan.action || tree !== p.tree) {
      delete p.edits.directory;
      p.fromParent = false;
    }
    delete p.edits.prefix;
    delete p.edits.branch;
    p.source = p.tree = tree;
    p.plan = { action: 'use', ...plan };
    if (p.hg) mercurial.load(p, tree);
    p.active = null;
    draw(p);
    p.trees.list.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest' });
  }

  function targets(p, list, query) {
    const saved = name => name && name === p.saved && p.savedLabel;
    const names = p.savedLabel && !p.names.includes(p.saved) ? [p.saved, ...p.names] : p.names;
    for (const name of names) {
      const item = p.hgTargets?.get(name);
      const label = item?.label || saved(name) || name;
      if (!label.toLowerCase().includes(query)) continue;
      const mark = item ? item.ref.kind === 'bookmark' : saved(name);
      const b = button('draft-target', label, icon(mark ? 'bookmark' : 'gitbranch'), el('bdi', 'raw', label));
      b.setAttribute('aria-pressed', String(name === p.target));
      b.tabIndex = -1;
      b.onclick = () => choose(name);
      list.append(b);
    }
    if (!query) {
      const clear = button('draft-target', none(), none());
      clear.setAttribute('aria-pressed', String(p.target === ''));
      clear.tabIndex = -1;
      clear.onclick = () => choose('');
      list.append(clear);
    }
    if (p.hg) mercurial.folders(p, list, query);
    function choose(name) {
      delete p.edits.target;
      p.target = name;
      draw(p, 'target');
      p.fields.target.focus();
    }
  }

  function branches(p, list, query) {
    const names = p.hg ? (p.branches || []).map(b => b.branch) : p.names;
    const bound = new Map(p.data.worktrees.map(w => [w.branch, w]));
    for (const name of new Set([p.tree.branch, ...names, ...bound.keys()])) {
      if (!name || !name.toLowerCase().includes(query)) continue;
      const selected = name === p.tree.branch;
      const tree = selected ? p.tree : bound.get(name);
      const label = selected ? tr('Current worktree', '当前工作树')
        : tree ? treeName(p, tree) : tr('Not checked out', '未绑定');
      const row = el('div', 'draft-branch-row');
      row.title = tree?.path || name;
      row.append(icon('gitbranch'), el('bdi', 'raw', name), el('small', '', label));
      if (selected) row.append(icon('check'));
      list.append(row);
    }
  }

  function drawPanel(p) {
    const key = p.active || 'directory';
    const trees = key === 'directory';
    p.trees.box.hidden = !trees;
    p.options.hidden = trees;
    if (trees) {
      p.options.className = 'draft-options';
      p.list.replaceChildren();
      return drawTrees(p);
    }
    const field = p.fields[key], query = field.value.trim().toLowerCase();
    const cls = { prefix: 'prefixes', branch: 'branches', target: 'targets' };
    p.options.className = `draft-options draft-${cls[key]}`;
    const label = key === 'target' && p.hg ? tr('Mainline branch', '主线分支') : field.getAttribute('aria-label');
    const list = p.list;
    list.replaceChildren();
    p.heading.textContent = label;
    if (key === 'prefix') prefixes.choices(list, query, name => {
      edit(p, 'prefix', name);
      field.focus();
    });
    if (key === 'target') targets(p, list, query);
    if (key === 'branch') branches(p, list, query);
    if (!list.childElementCount) list.append(el('p', '', tr('No matches', '没有匹配项')));
  }

  function drawTrees(p) {
    const { tree, data } = p;
    const selected = fullName(p.fields, 'directory') === treeName(p, tree);
    const { list } = p.trees;
    const { directory, prefix } = p.fields;
    const query = p.active === 'directory' ? directory.value.trim().toLowerCase() : '';
    const active = list.contains(document.activeElement) && document.activeElement.dataset.key;
    const items = [];
    const group = prefix.value.trim();
    const priority = w => Number(treeName(p, w).startsWith(group + '/'));
    const rows = group ? [...data.worktrees].sort((a, b) => priority(b) - priority(a)) : data.worktrees;
    for (const w of rows) {
      if (![w.path, short(w.path), w.branch, w.bookmark].join(' ').toLowerCase().includes(query)) continue;
      const users = data.occupancy[w.path]?.users;
      const busy = users?.some(u => u.running);
      const count = users && tr(`${users.length} chats`, `${users.length} 对话`);
      const status = busy ? tr('Running', '运行中') : tr('Idle', '空闲');
      const missing = data.invalidSnapshot ? snapshots.empty(data) : tr('Not refreshed', '尚未刷新');
      const tags = [w.main && tr('Main', '主工作树'), users ? `${count} · ${status}` : missing];
      const info = el('small', busy ? 'running' : '', tags.filter(Boolean).join(' · '));
      if (users) info.title = users.map(u => u.title).join('\n');
      const path = el('span', 'draft-path');
      path.append(el('bdi', 'raw', w.path));
      const branch = el('bdi', 'raw', w.branch || (w.node || '').slice(0, 10));
      const ref = el('span', 'draft-ref');
      ref.append(icon('gitbranch'), branch);
      if (w.bookmark) ref.append(icon('bookmark'), el('bdi', 'raw', w.bookmark));
      const b = button('draft-option', w.path, path, ref, info);
      b.dataset.key = w.path;
      b.tabIndex = -1;
      b.disabled = !w.identity || (w.unregistered && !w.selectable && !w.needsTrust);
      const chosen = selected && w === tree;
      b.setAttribute('aria-pressed', String(chosen));
      if (chosen) b.append(icon('check'));
      b.onclick = guard(() => select(p, w));
      items.push(b);
    }
    list.replaceChildren(...items);
    if (!items.length) list.append(el('p', '', tr('No matches', '没有匹配项')));
    if (active) (items.find(b => b.dataset.key === active) || directory).focus({ preventScroll: true });
  }

  function applySnapshot(p, data) {
    // Draft-only reference reads and choices never mutate the shared snapshot.
    const existing = new Map(p.data.worktrees.map(w => [w.path, w]));
    const visible = data.worktrees.filter(w => !w.bare && !w.prunable);
    const rows = visible.map(w => {
      const old = existing.get(w.path);
      if (!old || old.identity !== w.identity) return { ...w };
      const refs = p.hg && old.refs;
      const switched = old.bookmark !== w.bookmark || old.branch !== w.branch;
      const changed = refs && (old.node !== w.node || switched);
      if (changed && (data.stage === 'done' || !data.stage)) {
        delete old.refs;
        old.failed = '';
      }
      if (refs && data.stage && data.stage !== 'done') return old;
      delete old.error;
      return Object.assign(old, w);
    });
    const root = rows.find(w => w.path === data.root);
    if (!root) rows.unshift(p.data.here);
    else if (data.here && !p.hg) Object.assign(root, data.here);
    const recent = w => Math.max(0, ...(data.occupancy[w.path]?.users || []).map(u => u.updated));
    rows.sort((a, b) => Number(!!b.main) - Number(!!a.main) || recent(b) - recent(a));
    p.data.worktrees = rows;
    p.data.occupancy = data.occupancy;
    p.data.invalidSnapshot = data.invalidSnapshot;
    p.data.refreshed = data.refreshed;
    p.data.main = data.main;
    p.root = root || p.data.here;
    // Typing a name can preview a cached match, but never changes the source of a new worktree.
    if (!p.tree) p.source = p.tree = p.root;
    if (!rows.includes(p.source)) {
      p.invalidTree = true;
      p.source = p.root;
    }
    if (!rows.includes(p.tree)) {
      p.tree = p.source;
      p.plan = { action: 'use' };
    }
    if (p.trees) {
      p.trees.header.querySelector('.tree-refresh').title = snapshots.title(data);
      if (data.stage && data.stage !== 'done') return drawPanel(p);
      if (p.hg) {
        mercurial.load(p, p.root);
        mercurial.load(p, p.tree);
      } else p.main = rows.find(w => w.main)?.branch;
      draw(p);
    }
  }

  function typedTarget(p, value) {
    if (!value) return '';
    const matches = p.names.filter(n => (p.hgTargets?.get(n)?.label || n) === value);
    return matches.length === 1 ? matches[0] : null;
  }

  function split(name) {
    const slash = name.lastIndexOf('/');
    return [name.slice(0, Math.max(0, slash)), name.slice(slash + 1)];
  }

  function fullName(fields, key) {
    const prefix = fields.prefix.value.trim(), name = fields[key].value.trim();
    return prefix ? `${prefix}/${name}` : name;
  }

  function edit(p, key, raw, inserted) {
    p.active = key;
    const fields = p.fields, value = raw.trim();
    p.edits[key] = raw;
    if (key === 'target') {
      p.target = typedTarget(p, value);
      return draw(p, 'target');
    }
    p.plan = { action: 'use' };
    if (key === 'branch') {
      p.manualBranch = true;
      // Only a whole pasted name sets the shared prefix. Typing a slash can be a branch search.
      if (inserted !== raw || !raw.includes('/') || raw.startsWith('/') || raw.endsWith('/')) return draw(p);
      [p.edits.prefix, p.edits.branch] = split(raw);
      fields.prefix.value = p.edits.prefix;
    }
    if (key === 'prefix') {
      fields.prefix.value = raw;
      // A child starts with the full parent-derived branch, not an implicit directory prefix.
      p.edits.branch = split(fields.branch.value)[1];
    }
    p.edits.directory = fields.directory.value;
    p.edits.prefix = fields.prefix.value;
    const name = fullName(fields, 'directory');
    const matches = p.data.worktrees.filter(w => treeName(p, w) === name);
    if (matches.length === 1 && matches[0].identity) {
      p.tree = matches[0];
      p.invalidTree = false;
      if (p.hg) mercurial.load(p, p.tree);
    }
    if (!p.manualBranch && matches.length) delete p.edits.branch;
    else if (!p.manualBranch && key === 'directory') {
      const source = p.fromParent ? p.data.child.source : p.source;
      const branch = split(source.branch || '')[1], stem = baseName(source.path);
      p.edits.branch = value.startsWith(stem + '-') && branch ? branch + value.slice(stem.length) : value;
    }
    draw(p);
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
    const name = fullName(p.fields, 'directory'), ref = fullName(p.fields, 'branch');
    const trees = p.data.worktrees;
    const matches = trees.filter(w => treeName(p, w) === name);
    const fresh = !matches.length;
    if (p.edits.directory !== undefined && (matches.length > 1 ||
        (p.fromParent && name === p.data.child.directory && !fresh))) {
      status(directory, 'conflict', tr('Worktree name in use.', '工作树名称已占用。'));
    } else if (fresh && name.split('/').some(part =>
      !/^[\p{L}\p{N}_.-][\p{L}\p{N}_. -]{0,99}$/u.test(part) || /\.$|^\.(git|hg)$/i.test(part))) {
      status(directory, 'invalid', tr('Invalid worktree path.', '工作树路径无效。'));
    } else status(directory, fresh ? 'new' : '');

    const exists = p.hg ? p.branches?.some(b => b.branch === ref) : p.names.includes(ref);
    if (!fresh && (ref === p.tree.branch || p.edits.branch === undefined)) {
      status(branch, '');
    } else if (exists || (ref && trees.some(w => w.branch === ref))) {
      status(branch, 'conflict', tr('Branch already exists. Select its worktree.', '分支已存在，请选择对应工作树。'));
    } else if (!p.hg && ref && p.names.some(n => n.startsWith(ref + '/') || ref.startsWith(n + '/'))) {
      status(branch, 'conflict', tr('Conflicting branch path.', '与已有分支路径冲突。'));
    } else if (p.hg && !fresh && p.tree.refs?.bookmarks.some(b => b.bookmark === ref)) {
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
    function input(key, title, symbol) {
      const label = el('label'), field = el('input');
      field.name = key;
      field.setAttribute('aria-label', title);
      field.placeholder = key === 'target' ? none() : title;
      field.autocomplete = 'off';
      field.spellcheck = false;
      field.onfocus = () => {
        p.active = key;
        drawPanel(p);
      };
      field.oninput = e => edit(p, key, field.value, e.data);
      p.fields[key] = field;
      if (symbol) label.append(icon(symbol));
      label.append(field);
      if (symbol) label.append(el('small'));
      box.append(label);
      if (key !== 'branch') bar.listKeys(box, field, key === 'directory' ? p.trees.list : p.list);
    }
    input('prefix', tr('Prefix', '前缀'));
    input('directory', tr('Worktree', '工作树'), 'folder');
    input('branch', tr('Branch', '分支'), 'gitbranch');
    input('target', mainLabel(), 'gitmerge');
    return box;
  }

  function draw(p, change = 'selection') {
    const { tree, hg, target } = p;
    if (hg && change !== 'target') mercurial.controls(p);
    const saved = hg && target && target === p.saved && p.savedLabel;
    const [prefix, directory] = split(treeName(p, tree));
    const branch = tree.branch || '';
    const defaults = { directory, prefix, branch: prefix && branch.startsWith(prefix + '/')
      ? branch.slice(prefix.length + 1) : branch,
      target: p.hgTargets?.get(target)?.label || saved || target || '' };
    for (const [key, field] of Object.entries(p.fields)) {
      const value = p.edits[key] ?? defaults[key];
      if (field.value !== value) field.value = value;
      field.title = key === 'directory' && value === defaults.directory ? tree.path : value;
    }
    showStatus(p);
    drawPanel(p);
    const mark = hg && p.plan.action !== 'deactivate' && p.bookmark.textContent;
    p.hint.title = [fullName(p.fields, 'directory'), fullName(p.fields, 'branch'), mark].filter(Boolean).join(' · ')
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
    p.trees = treeList(p);
    snapshots.controls(p.trees.header, data);
    p.unwatch = snapshots.watch(p.trees.box, data, next => {
      if (current(p)) applySnapshot(p, next);
    });
    if (hg) {
      p.bookmark = button('draft-bookmark', '');
      p.addBookmark = button('draft-add', mercurial.title(), '＋', icon('bookmark'), el('span', '', mercurial.title()));
      p.addBookmark.onclick = guard(() => ask(p, mercurial.add, p));
      p.trees.header.append(p.bookmark, p.addBookmark);
      p.message = el('div', 'draft-message');
      p.trees.box.append(p.message);
    }
    p.options = el('div', 'draft-options');
    p.heading = el('strong');
    p.list = el('div', 'draft-choices');
    p.options.append(p.heading, p.list);
    p.hint = fields(p);
    bar.listKeys(p.list, null, p.list);
    bar.listKeys(p.trees.list, null, p.trees.list);
    panel.replaceChildren(p.hint, p.trees.box, p.options);
    panel.hidden = false;
    draw(p);
  }

  async function load(p) {
    try {
      // openFolder first clears the previous session, then installs the new overview.
      if (view.opening) await view.opening;
      if (!current(p)) return;
      // A layout-only parent has no checkout to inherit.
      const parent = view.newParent;
      const query = parent && !parent.startsWith('empty-') ? { parent } : {};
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
      if (data.child?.error) {
        toast(`${data.child.error} ${tr('Select a worktree manually.', '请手动选择工作树。')}`);
      }
      if (data.child?.source) {
        const { directory, branch, target } = data.child;
        p.edits = { directory, prefix: '', branch };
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
    if (view.session || view.projectView || view.going || !view.cwd) return;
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
    if (worktree?.action === 'branch' || worktree?.action === 'worktree') {
      prefixes.remember(split(worktree.branch)[0]);
    }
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
    const directory = fullName(fields, 'directory');
    if (!fields.directory.value.trim()) throw new Error(tr('Name the worktree.', '请填写工作树名称。'));
    const typed = p.edits.directory !== undefined;
    if (!firstSend && (typed || tree !== p.root || plan.action !== 'use' || p.edits.branch !== undefined)) {
      throw new Error(tr('Send a first message to use this checkout.', '请先发送首条消息以使用所选工作位置。'));
    }
    let creating = p.fromParent && directory === data.child.directory;
    if (typed && !creating) {
      const live = await get('checkout-picker', { picker: 'draft' }, p.controller.signal);
      if (!current(p) || plan !== p.plan) return null;
      const matches = live.worktrees.filter(w => treeName(p, w) === directory);
      if (matches.length > 1) throw new Error(tr('Select a worktree from the list.', '有同名工作树，请从列表选择。'));
      creating = !matches.length;
      // Keep a previewed path and identity for the server to check, even if its name was reused.
      if (creating) tree = p.source;
      else if (directory !== treeName(p, tree)) tree = matches[0];
    }
    if (tree.needsTrust && (!await ask(p, trustShare, tree) || !current(p))) return null;
    if (hg) {
      await mercurial.ready(p, tree);
      if (!current(p) || plan !== p.plan) return null;
      if (tree.failed) throw new Error(tree.failed);
    }
    const branch = fullName(fields, 'branch');
    if (creating || p.manualBranch) {
      if (!fields.branch.value.trim()) throw new Error(tr('Name the branch.', '请填写分支名称。'));
      if (creating) {
        if (p.fromParent) tree = data.child.source;
        plan = { action: 'worktree', directory, branch, fromParent: p.fromParent };
      } else if (branch !== tree.branch) plan = { action: 'branch', branch };
    }
    const key = p.target === null && !hg ? fields.target.value.trim() : p.target;
    if (key === null) throw new Error(tr('Choose an existing mainline.', '请选择已有主线。'));
    p.submittedTarget = key;
    const target = hg ? p.hgTargets.get(key)?.ref || '' : key;
    return { worktree: { ...plan, vcs: data.vcs, cwd: data.cwd, path: tree.path, identity: tree.identity,
      expected: tree.branch, bookmark: tree.bookmark, target } };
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
