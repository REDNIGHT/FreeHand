// A named branch and an optional active bookmark describe one Hg checkout, not two competing locations.
window.freehandHgDraft = ({ tr, button, select, current, get, draw, trustShare, ask }) => {
  const key = (kind, name, path = '') => JSON.stringify([kind, name, path]);
  const branchKey = name => key('branch', name);
  const title = () => tr('New bookmark');
  // The rows belong to one draft page. Reuse both successful reads and requests still in flight.
  function read(p, tree) {
    if (tree.refs) return Promise.resolve();
    if (tree.reading) return tree.reading;
    tree.failed = '';
    const query = { picker: 'hg-refs', root: p.data.root, path: tree.path, identity: tree.identity,
      ...(p.branches ? { shared: '1' } : {}) };
    tree.reading = get('checkout-picker', query, p.controller.signal).then(result => {
      if (!current(p)) return;
      // Share named refs within this draft only. Current branch and private bookmarks always belong to tree.
      p.branches ??= result.refs.branches;
      result.refs.branches = p.branches;
      Object.assign(tree, result);
      targets(p, tree);
    }).catch(err => { tree.failed = err.message; }).finally(() => {
      tree.reading = null;
      if (current(p) && (p.tree === tree || p.root === tree)) draw(p, 'refs');
    });
    return tree.reading;
  }

  function load(p, tree) {
    if (tree.refs || tree.reading || tree.needsTrust) return;
    read(p, tree);
  }

  function controls(p) {
    const { tree, plan } = p;
    const editing = p.edits.branch !== undefined || p.edits.directory !== undefined;
    const mark = plan.newBookmark || tree.bookmark;
    p.bookmark.hidden = editing || !mark;
    p.bookmark.textContent = p.bookmark.hidden ? '' : mark;
    p.bookmark.title = plan.action === 'deactivate' ? tr('Keep bookmark') : tr('No bookmark');
    p.bookmark.setAttribute('aria-pressed', String(plan.action !== 'deactivate'));
    p.bookmark.onclick = () => select(p, tree, plan.action === 'use' ? { action: 'deactivate', node: tree.node } : {});
    p.addBookmark.disabled = editing || tree.rev < 0 || !tree.refs;
    p.message.replaceChildren();
    if (tree.refs) return;
    const pending = tr('Loading branches and bookmarks…');
    const trust = tr('Trust this Share to read its references');
    const message = tree.needsTrust ? trust : tree.failed || pending;
    const status = el('p', '', message);
    status.setAttribute('role', 'status');
    if (tree.failed || tree.needsTrust) {
      const retry = button('draft-add', '', tree.needsTrust ? tr('Trust…') : tr('Retry'));
      retry.onclick = guard(async () => {
        if (tree.needsTrust) {
          if (!await ask(p, trustShare, tree) || !current(p) || tree !== p.tree) return;
          tree.needsTrust = false;
          tree.selectable = true;
        }
        load(p, tree);
        draw(p);
      });
      status.append(retry);
    }
    p.message.append(status);
  }

  function folders(p, list, query) {
    for (const w of p.data.worktrees) {
      if (w.refs || w.reading || !w.identity || w.unregistered || !p.data.main) continue;
      const label = tr('Load bookmarks') + ` · ${baseName(w.path)}`;
      if (!label.toLowerCase().includes(query)) continue;
      const load = button('hg-load-marks', w.path, label);
      load.tabIndex = -1;
      load.onclick = guard(async () => {
        load.disabled = true;
        load.textContent = tr('Loading…');
        await read(p, w);
        if (!current(p)) return;
        draw(p, 'target');
        if (w.failed) toast(w.failed);
      });
      list.append(load);
    }
  }

  async function ready(p, tree) {
    if (!tree.refs && !tree.failed) await read(p, tree);
    if (!current(p) || p.tree !== tree) return;
    if (tree.failed) throw new Error(tree.failed);
    // A quick switch can finish before the initial checkout supplies the project default.
    if (p.target === undefined) {
      await p.root.reading;
      if (!current(p) || p.tree !== tree) return;
      if (p.target === undefined) throw new Error(tr('Choose a mainline or “No mainline”.'));
    }
    if (p.target && !p.hgTargets.has(p.target)) {
      const source = p.savedSource;
      if (source) await read(p, source);
      if (!p.hgTargets.has(p.target)) throw new Error(tr('Select the mainline again.'));
    }
  }

  function targets(p, loaded) {
    if (!loaded) {
      p.hgTargets = new Map();
      p.mainTree = p.data.worktrees.find(w => w.main && !w.unregistered) || p.root;
      p.main = '';
      return;
    }
    const refs = p.hgTargets;
    const add = (kind, name, node, { path, identity } = loaded) => {
      const mark = kind === 'bookmark';
      const label = mark && loaded !== p.mainTree ? `${name} · ${baseName(path)}` : name;
      const id = key(kind, name, mark ? path : '');
      if (!refs.has(id)) p.names.push(id);
      refs.set(id, { label, ref: { kind, name, node, path, identity } });
    };
    if (loaded === p.mainTree || (loaded === p.root && !p.mainTree.refs)) {
      for (const b of p.branches) if (!b.closed) add('branch', b.branch, b.node);
      // A new parent branch has a name and a working folder, but no changeset yet.
      const child = p.data.child;
      if (child?.target && !refs.has(branchKey(child.target))) add('branch', child.target, null, child.source);
      p.main = key('branch', loaded.branch);
    }
    if (loaded === p.root || (!loaded.unregistered && p.data.main)) {
      for (const b of loaded.refs.bookmarks) add('bookmark', b.bookmark, b.node);
    }
    if (p.target === undefined && p.root.refs) {
      p.target = refs.has(p.saved) || p.saved === '' ? p.saved : refs.has(p.main) ? p.main : '';
      // A remembered private bookmark must not trigger a scan of its Share just to show the label.
      if (p.saved && !refs.has(p.saved)) {
        let saved;
        try { saved = JSON.parse(p.saved); } catch { return; }
        if (saved?.[0] !== 'bookmark' || typeof saved[1] !== 'string') return;
        const source = p.data.worktrees.find(w => w.path === saved[2] && !w.unregistered && !w.refs);
        if (source) {
          p.savedSource = source;
          p.savedLabel = `${saved[1]} · ${baseName(source.path)}`;
          p.target = p.saved;
        }
      }
    }
  }

  function add(p) {
    const { tree } = p;
    return openDialog((box, done) => {
      const form = el('form', 'hg-share-form hg-draft-form');
      const field = (label, input) => {
        const wrap = el('label', '', label);
        wrap.append(input);
        form.append(wrap);
      };
      const name = el('input');
      name.type = 'text';
      name.maxLength = 80;
      name.name = 'name';
      const words = input.value.toLowerCase().match(/[a-z0-9]+/g) || [];
      const slug = words.slice(0, 5).join('-').slice(0, 40);
      name.value = `freehand/${slug || new Date().toISOString().slice(0, 10)}`;
      name.required = true;
      form.append(el('h2', '', title()), el('p', 'raw', tree.path));
      field(tr('Bookmark name'), name);
      form.append(el('p', '', tr('Activate on first send without creating a branch.')));
      const error = el('p', 'wb-error'), actions = el('div', 'row');
      const cancel = button('btn', '', tr('Cancel'));
      cancel.onclick = () => done(null);
      actions.append(cancel, el('button', 'btn ink', tr('Choose')));
      form.append(error, actions);
      form.onsubmit = event => {
        event.preventDefault();
        const newBookmark = name.value.trim();
        if (!newBookmark) return;
        if (tree.refs.branches.some(b => b.branch === newBookmark) ||
            tree.refs.bookmarks.some(b => b.bookmark === newBookmark)) {
          error.textContent = tr('Name already in use.');
          return;
        }
        select(p, tree, { action: 'bookmark', newBookmark, node: tree.node });
        done(null);
      };
      box.append(form);
      setTimeout(() => name.select());
    });
  }
  return { targets, branchKey, add, title, load, controls, folders, ready };
};
