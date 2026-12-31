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
  const mercurial = window.freehandHgDraft({ tr, button, current, get, draw, trustShare, ask, status });
  const mainLabel = () => tr('Mainline');
  const none = () => tr('No mainline');
  const treeLabel = hg => hg ? 'Hg Share' : tr('Worktrees');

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

  function matchingTrees(p, name, rows = p.data.worktrees) {
    return rows.filter(tree => treeName(p, tree) === name);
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

  function select(p, tree) {
    if (!current(p)) return;
    p.invalidTree = false;
    p.manualBranch = false;
    p.fromParent = false;
    delete p.edits.directory;
    delete p.edits.prefix;
    delete p.edits.branch;
    delete p.edits.bookmark;
    p.source = p.tree = tree;
    p.plan = { action: 'use' };
    if (p.hg) mercurial.load(p, tree);
    p.active = null;
    draw(p);
    p.trees.list.querySelector('[aria-pressed=true]')?.scrollIntoView({ block: 'nearest' });
  }

  function targets(p, list, query) {
    function add(name, label, ...content) {
      const option = button('draft-target', label, ...content);
      option.setAttribute('aria-pressed', String(name === p.target));
      option.tabIndex = -1;
      option.onclick = () => {
        delete p.edits.target;
        p.target = name;
        draw(p, 'target');
        p.fields.target.focus();
      };
      list.append(option);
    }

    if (p.hg) {
      mercurial.loadMainlines(p);
      if (!query) add('', none(), none());
      const duplicates = duplicateHgBookmarks(p.hgTargets.values());
      for (const marks of [false, true]) {
        let heading = true;
        for (const [id, ref] of p.hgTargets) {
          if (!!ref.bookmark !== marks) continue;
          const name = ref.bookmark || ref.branch;
          if (!name.toLowerCase().includes(query)) continue;
          if (heading) list.append(el('div', 'sub', marks ? tr('Bookmarks') : tr('Branches')));
          heading = false;
          const label = hgTargetLabel(bar.refLabel, ref, p.mainPath, p.data.worktreeBase, duplicates);
          add(id, marks ? hgTargetTitle(ref) : name, label);
        }
      }
      if (p.loadingMarks) list.append(el('p', '', tr('Loading…')));
      return;
    }
    for (const name of p.names) {
      if (name.toLowerCase().includes(query)) add(name, name, icon('gitbranch'), el('bdi', 'raw', name));
    }
    if (!query) add('', none(), none());
  }

  function branches(p, list, query) {
    const names = p.hg ? (p.branches || []).map(b => b.branch) : p.names;
    const bound = new Map(p.data.worktrees.map(w => [w.branch, w]));
    for (const name of new Set([p.tree.branch, ...names, ...bound.keys()])) {
      if (!name || !name.toLowerCase().includes(query)) continue;
      const selected = name === p.tree.branch;
      const tree = selected ? p.tree : bound.get(name);
      const label = selected ? tr('Current worktree')
        : tree ? treeName(p, tree) : tr('Not checked out');
      const row = el('div', 'draft-branch-row');
      row.title = tree?.path || name;
      row.append(icon('gitbranch'), el('bdi', 'raw', name), el('small', '', label));
      if (selected) row.append(icon('check'));
      list.append(row);
    }
  }

  function drawPanel(p) {
    const { active, fields, options, list } = p;
    // Before a field gets focus, show all worktrees, not just the prefilled directory.
    const query = active ? fields[active].value.trim().toLowerCase() : '';
    const showTrees = !active || active === 'directory';
    p.trees.box.hidden = !showTrees;
    options.hidden = showTrees;
    list.replaceChildren();
    if (showTrees) {
      options.className = 'draft-options';
      return drawTrees(p, query);
    }
    const field = fields[active];
    p.heading.textContent = field.getAttribute('aria-label');
    if (active === 'prefix') {
      options.className = 'draft-options draft-prefixes';
      prefixes.choices(list, query, name => {
        field.value = name;
        edit(p, 'prefix');
        field.focus();
      });
    } else if (active === 'branch') {
      options.className = 'draft-options draft-branches';
      branches(p, list, query);
    } else if (active === 'bookmark') {
      options.className = 'draft-options draft-bookmarks';
      mercurial.bookmarks(p, list, query);
    } else {
      options.className = 'draft-options draft-targets';
      targets(p, list, query);
    }
    if (!list.childElementCount) list.append(el('p', '', tr('No matches')));
  }

  function drawTrees(p, query) {
    const { tree, data } = p;
    const selected = fullName(p.fields, 'directory') === treeName(p, tree);
    const { list } = p.trees;
    const { directory, prefix } = p.fields;
    const active = list.contains(document.activeElement) && document.activeElement.dataset.key;
    const items = [];
    const group = prefix.value.trim();
    const priority = w => Number(treeName(p, w).startsWith(group + '/'));
    const rows = group ? [...data.worktrees].sort((a, b) => priority(b) - priority(a)) : data.worktrees;
    for (const w of rows) {
      if (![w.path, short(w.path), w.branch, w.bookmark].join(' ').toLowerCase().includes(query)) continue;
      const users = data.occupancy[w.path]?.users;
      const busy = users?.some(u => u.running);
      const count = users && tr("$1 chats", users.length);
      const status = busy ? tr('Running') : tr('Idle');
      const missing = data.invalidSnapshot ? snapshots.empty(data) : tr('Not refreshed');
      const tags = [w.main && tr('Main'), users ? `${count} · ${status}` : missing];
      const info = el('small', busy ? 'running' : '', tags.filter(Boolean).join(' · '));
      if (users) info.title = users.map(u => u.title).join('\n');
      const path = el('span', 'draft-path');
      path.append(el('bdi', 'raw', w.path));
      const branch = el('bdi', 'raw', w.branch || (w.node || '').slice(0, 10));
      const ref = el('span', 'draft-ref');
      ref.append(icon('gitbranch'), branch);
      if (w.bookmark) ref.append(icon('bookmark'), el('bdi', 'raw', w.bookmark));
      ref.title = [branch.textContent, w.bookmark].filter(Boolean).join(' · ');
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
    if (!items.length) list.append(el('p', '', tr('No matches')));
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
    if (!p.hg) return p.names.includes(value) ? value : null;
    const matches = [...p.hgTargets].filter(([, ref]) => (ref.bookmark || ref.branch) === value);
    return matches.length === 1 ? matches[0][0] : null;
  }

  function splitName(name) {
    const slash = name.lastIndexOf('/');
    if (slash < 0) return { prefix: '', leaf: name };
    return { prefix: name.slice(0, slash), leaf: name.slice(slash + 1) };
  }

  function fullName(fields, key) {
    const prefix = fields.prefix.value.trim(), name = fields[key].value.trim();
    return prefix ? `${prefix}/${name}` : name;
  }

  function previewDirectory(p, key) {
    const { fields, edits } = p;
    edits.directory = fields.directory.value;
    edits.prefix = fields.prefix.value;
    const matches = matchingTrees(p, fullName(fields, 'directory'));
    if (matches.length === 1 && matches[0].identity) {
      p.tree = matches[0];
      p.invalidTree = false;
      if (p.hg) mercurial.load(p, p.tree);
    }
    if (p.manualBranch) return;
    if (matches.length) {
      delete edits.branch;
    } else if (key === 'directory') {
      const source = p.fromParent ? p.data.child.source : p.source;
      const branch = splitName(source.branch || '').leaf;
      const stem = baseName(source.path), name = edits.directory.trim();
      edits.branch = name.startsWith(stem + '-') && branch ? branch + name.slice(stem.length) : name;
    }
  }

  function edit(p, key, inserted) {
    p.active = key;
    const { fields, edits } = p;
    const raw = fields[key].value;
    if (key === 'target') {
      edits.target = raw;
      return draw(p, 'target');
    }
    p.plan = { action: 'use' };
    if (key === 'bookmark') {
      edits.bookmark = raw;
      return draw(p);
    }
    if (key === 'branch') {
      p.manualBranch = true;
      edits.branch = raw;
      // Only a whole pasted name sets the shared prefix. Typing a slash can be a branch search.
      if (inserted !== raw || !raw.includes('/') || raw.startsWith('/') || raw.endsWith('/')) return draw(p);
      const { prefix, leaf } = splitName(raw);
      fields.prefix.value = prefix;
      edits.branch = leaf;
    } else if (key === 'prefix') {
      // A child starts with the full parent-derived branch, not an implicit directory prefix.
      edits.branch = splitName(fields.branch.value).leaf;
    }
    previewDirectory(p, key);
    draw(p);
  }

  function status(field, { state, reason }) {
    const badge = field.nextElementSibling;
    badge.textContent = state === 'new' ? tr('New') : state === 'conflict' ? tr('Conflict')
      : state === 'invalid' ? tr('Invalid') : '';
    field.parentNode.dataset.state = state;
    field.setAttribute('aria-invalid', String(!!reason));
    if (reason) field.title = reason;
    badge.title = reason || '';
  }

  function directoryStatus(p, name, matches) {
    if (p.edits.directory !== undefined && (matches > 1 ||
        (p.fromParent && name === p.data.child.directory && matches))) {
      return { state: 'conflict', reason: tr('Worktree name in use.') };
    }
    if (matches) return { state: '' };
    if (name.split('/').some(part =>
      !/^[\p{L}\p{N}_.-][\p{L}\p{N}_. -]{0,99}$/u.test(part) || /\.$|^\.(git|hg)$/i.test(part))) {
      return { state: 'invalid', reason: tr('Invalid worktree path.') };
    }
    return { state: 'new' };
  }

  function branchStatus(p, ref, fresh) {
    const exists = p.hg ? p.branches?.some(b => b.branch === ref) : p.names.includes(ref);
    if (exists || (ref && p.data.worktrees.some(w => w.branch === ref))) {
      return { state: 'conflict', reason: tr('Branch already exists. Select its worktree.') };
    }
    if (!p.hg && ref && p.names.some(n => n.startsWith(ref + '/') || ref.startsWith(n + '/'))) {
      return { state: 'conflict', reason: tr('Conflicting branch path.') };
    }
    if (p.hg && !fresh && p.tree.refs?.bookmarks.some(b => b.bookmark === ref)) {
      return { state: 'conflict', reason: tr('Name already in use.') };
    }
    const valid = p.hg ? mercurial.validName(ref)
      : ref && ref.length <= 200 && !/^-|^HEAD$|[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{|\/\//.test(ref)
        && !/(^|\/)\.|\.lock(\/|$)|[./]$|^\//.test(ref);
    return valid ? { state: 'new' } : { state: 'invalid', reason: tr('Invalid branch name.') };
  }

  function showStatus(p) {
    const { directory, branch, target } = p.fields;
    const name = fullName(p.fields, 'directory'), ref = fullName(p.fields, 'branch');
    const matches = matchingTrees(p, name).length;
    const usingBranch = matches > 0 && (ref === p.tree.branch || p.edits.branch === undefined);
    status(directory, directoryStatus(p, name, matches));
    status(branch, usingBranch ? { state: '' } : branchStatus(p, ref, !matches));
    if (p.hg) mercurial.showBookmark(p, !matches, usingBranch ? p.tree.branch : ref);
    status(target, p.target === null
      ? { state: 'invalid', reason: tr('Choose an existing mainline.') } : { state: '' });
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
      field.oninput = e => edit(p, key, e.data);
      p.fields[key] = field;
      if (symbol) label.append(icon(symbol));
      label.append(field);
      if (symbol) label.append(el('small'));
      box.append(label);
      if (key !== 'branch') bar.listKeys(box, field, key === 'directory' ? p.trees.list : p.list);
    }
    input('prefix', tr('Prefix'));
    input('directory', tr('Worktree'), 'worktree');
    input('branch', tr('Branch'), 'gitbranch');
    if (p.hg) input('bookmark', tr('Bookmark'), 'bookmark');
    input('target', mainLabel(), 'gitmerge');
    return box;
  }

  function draw(p, change = 'selection') {
    const { tree, hg } = p;
    // Lazy bookmark reads can make a typed name ambiguous. An explicit selection keeps its exact identity.
    if (p.edits.target !== undefined) p.target = typedTarget(p, p.edits.target.trim());
    const target = p.target;
    if (hg && change !== 'target') mercurial.controls(p);
    const ref = p.hgTargets?.get(target);
    const { prefix, leaf: directory } = splitName(treeName(p, tree));
    const branch = tree.branch || '';
    const defaults = { directory, prefix, branch: prefix && branch.startsWith(prefix + '/')
      ? branch.slice(prefix.length + 1) : branch,
      target: ref?.bookmark || ref?.branch || target || '' };
    for (const [key, field] of Object.entries(p.fields)) {
      if (key === 'bookmark') continue;
      const value = p.edits[key] ?? defaults[key];
      if (field.value !== value) field.value = value;
      field.title = key === 'directory' && value === defaults.directory ? tree.path : value;
    }
    if (hg) {
      const field = p.fields.target;
      field.previousElementSibling.replaceWith(icon(ref?.bookmark ? 'bookmark' : ref ? 'gitbranch' : 'gitmerge'));
      if (ref?.bookmark) field.title = hgTargetTitle(ref);
    }
    showStatus(p);
    drawPanel(p);
    const mark = p.fields.bookmark?.value.trim();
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
        toast(`${data.child.error} ${tr('Select a worktree manually.')}`);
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
      const retry = button('draft-add', '', tr('Retry'));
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
      prefixes.remember(splitName(worktree.branch).prefix);
    }
  });
  function checkoutPlan(p, tree, { creating, directory, branch }) {
    let plan = p.plan;
    if (creating) plan = { action: 'worktree', directory, branch, fromParent: p.fromParent };
    else if (p.manualBranch && branch !== tree.branch) plan = { action: 'branch', branch };
    return p.hg ? mercurial.bookmarkPlan(p, tree, plan) : plan;
  }

  window.freehandNewSession = async firstSend => {
    sync();
    const p = page;
    if (!p) return {};
    await p.ready;
    if (!current(p)) return null;
    if (p.error) throw p.error;
    if (p.creating) throw new Error(tr('Wait for initialization to finish.'));
    if (!p.data) return {};
    if (p.invalidTree) throw new Error(tr('Select a worktree again.'));
    const { data, fields, hg } = p;
    let tree = p.tree;
    const selection = p.plan;
    const directory = fullName(fields, 'directory');
    if (!fields.directory.value.trim()) throw new Error(tr('Name the worktree.'));
    const typed = p.edits.directory !== undefined;
    if (!firstSend && (typed || tree !== p.root || p.edits.bookmark !== undefined || p.edits.branch !== undefined)) {
      throw new Error(tr('Send a first message to use this checkout.'));
    }
    let creating = p.fromParent && directory === data.child.directory;
    if (typed && !creating) {
      const live = await get('checkout-picker', { picker: 'draft' }, p.controller.signal);
      if (!current(p) || selection !== p.plan) return null;
      const matches = matchingTrees(p, directory, live.worktrees);
      if (matches.length > 1) throw new Error(tr('Select a worktree from the list.'));
      creating = !matches.length;
      // Keep a previewed path and identity for the server to check, even if its name was reused.
      if (creating) tree = p.source;
      else if (directory !== treeName(p, tree)) tree = matches[0];
    }
    if (tree.needsTrust && (!await ask(p, trustShare, tree) || !current(p))) return null;
    if (hg) {
      await mercurial.ready(p, tree);
      if (!current(p) || selection !== p.plan) return null;
      if (tree.failed) throw new Error(tree.failed);
    }
    if ((creating || p.manualBranch) && !fields.branch.value.trim()) throw new Error(tr('Name the branch.'));
    if (creating && p.fromParent) tree = data.child.source;
    const plan = checkoutPlan(p, tree, { creating, directory, branch: fullName(fields, 'branch') });
    const key = p.target === null && !hg ? fields.target.value.trim() : p.target;
    if (key === null) throw new Error(tr('Choose an existing mainline.'));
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
