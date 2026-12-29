// A named branch and an optional active bookmark describe one Hg checkout, not two competing locations.
window.freehandHgDraft = ({ tr, button, current, get, draw, trustShare, ask, status }) => {
  const key = (kind, name, path = '') => JSON.stringify([kind, name, path]);
  const branchKey = name => key('branch', name);
  const validName = name => /^[\p{L}\p{N}_][\p{L}\p{N}_. /-]{0,79}$/u.test(name) && !/^(\d+|tip|null|wdir)$/.test(name);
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
    const { tree } = p;
    p.fields.bookmark.disabled = !tree.refs || tree.rev < 0;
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
      const label = tr('Load bookmarks') + ` · ${hgTargetFolder(w.path, p.mainTree.path, p.data.worktreeBase)}`;
      if (!label.toLowerCase().includes(query)) continue;
      const load = button('hg-load-marks', w.path, label);
      load.tabIndex = -1;
      load.onclick = guard(async () => {
        load.disabled = true;
        load.textContent = tr('Loading…');
        const reading = read(p, w);
        p.fields.target.focus({ preventScroll: true });
        await reading;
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
    if (p.target && !p.hgTargets.get(p.target)?.ref) {
      const source = p.savedSource;
      if (source) await read(p, source);
      if (!p.hgTargets.get(p.target)?.ref) throw new Error(tr('Select the mainline again.'));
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
    const add = (kind, name, node, { path, identity } = loaded, branch = name) => {
      const bookmark = kind === 'bookmark' ? name : '';
      const id = key(kind, name, bookmark ? path : '');
      refs.set(id, { branch, bookmark, path, ref: { kind, name, node, path, identity } });
    };
    if (loaded === p.mainTree || (loaded === p.root && !p.mainTree.refs)) {
      for (const b of p.branches) if (!b.closed) add('branch', b.branch, b.node);
      // A new parent branch has a name and a working folder, but no changeset yet.
      const child = p.data.child;
      if (child?.target && !refs.has(branchKey(child.target))) add('branch', child.target, null, child.source);
      p.main = key('branch', loaded.branch);
    }
    if (loaded === p.root || (!loaded.unregistered && p.data.main)) {
      for (const b of loaded.refs.bookmarks) add('bookmark', b.bookmark, b.node, loaded, b.branch);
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
          refs.set(p.saved, { bookmark: saved[1], path: source.path });
          p.target = p.saved;
        }
      }
    }
  }

  function showBookmark(p, fresh, branch) {
    const { tree, fields, edits } = p;
    // A Share has private bookmarks. Only the current branch can activate one without switching branches.
    const usingBranch = !fresh && branch === tree.branch;
    p.bookmarks = new Map();
    if (!fresh) {
      for (const mark of tree.refs?.bookmarks || []) {
        // On a pending branch the active bookmark still points to the parent revision.
        const owner = mark.bookmark === tree.bookmark ? tree.branch : mark.branch;
        p.bookmarks.set(mark.bookmark, usingBranch && owner === branch ? '' : owner);
      }
    }
    const field = fields.bookmark;
    const value = edits.bookmark ?? (usingBranch ? tree.bookmark || '' : '');
    if (field.value !== value) field.value = value;
    const name = value.trim();
    field.title = name || tr('No bookmark');
    if (!name) return status(field, '');
    if (p.bookmarks.has(name)) {
      const owner = p.bookmarks.get(name);
      if (owner) {
        return status(field, 'conflict', `${tr('Name already in use.')} ${tr('Branch')}: ${owner}`);
      }
      return status(field, '');
    }
    if (branch === name || p.branches?.some(b => b.branch === name)) {
      return status(field, 'conflict', tr('Choose different names for the branch and bookmark.'));
    }
    if (validName(name)) status(field, 'new');
    else status(field, 'invalid', `${tr('Bookmark name')}: ${tr('Invalid')}`);
  }

  function bookmarks(p, list, query) {
    const field = p.fields.bookmark;
    function add(name, otherBranch) {
      const row = button('draft-target', name || tr('No bookmark'), icon('bookmark'),
        name ? el('bdi', 'raw', name) : tr('No bookmark'));
      row.tabIndex = -1;
      row.setAttribute('aria-pressed', String(field.value.trim() === name));
      if (otherBranch) {
        row.append(icon('gitbranch'), el('bdi', 'raw', otherBranch));
        row.disabled = true;
      }
      row.onclick = () => {
        field.value = name;
        field.dispatchEvent(new Event('input'));
        field.focus();
      };
      list.append(row);
    }
    for (const [name, otherBranch] of p.bookmarks) {
      if (name.toLowerCase().includes(query)) add(name, otherBranch);
    }
    if (!query) add('');
    if (!list.childElementCount && field.parentNode.dataset.state === 'new') {
      const row = el('div', 'draft-branch-row');
      row.append(icon('bookmark'), el('bdi', 'raw', field.value.trim()), el('small', '', tr('New bookmark')));
      list.append(row);
    }
  }

  function bookmarkPlan(p, tree, plan) {
    const name = p.edits.bookmark?.trim();
    if (name === undefined) return plan;
    if (plan.action !== 'use') return name ? { ...plan, newBookmark: name } : plan;
    if (name === tree.bookmark) return plan;
    const node = tree.node;
    if (!name) return { action: 'deactivate', node };
    const mark = tree.refs.bookmarks.find(b => b.bookmark === name);
    return mark ? { action: 'activate', activateBookmark: name, bookmarkNode: mark.node, node }
      : { action: 'bookmark', newBookmark: name, node };
  }
  return { targets, branchKey, validName, showBookmark, bookmarks, bookmarkPlan, load, controls, folders, ready };
};
