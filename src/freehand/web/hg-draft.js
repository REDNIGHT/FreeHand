// A named branch and an optional active bookmark describe one Hg checkout, not two competing locations.
window.freehandHgDraft = ({ tr, button, select, current, get, draw, trustShare, ask }) => {
  const key = (kind, name, path = '') => JSON.stringify([kind, name, path]);
  const branchKey = name => key('branch', name);
  const title = () => tr('New bookmark', '新建书签');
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
    p.bookmark.title = plan.action === 'deactivate' ? tr('Keep bookmark', '保留书签') : tr('No bookmark', '不使用书签');
    p.bookmark.setAttribute('aria-pressed', String(plan.action !== 'deactivate'));
    p.bookmark.onclick = () => select(p, tree, plan.action === 'use' ? { action: 'deactivate', node: tree.node } : {});
    p.addBookmark.disabled = editing || tree.rev < 0 || !tree.refs;
    p.message.replaceChildren();
    if (tree.refs) return;
    const pending = tr('Loading branches and bookmarks…', '正在加载分支和书签…');
    const trust = tr('Trust this Share to read its references', '信任此 Share 后可读取分支和书签');
    const message = tree.needsTrust ? trust : tree.failed || pending;
    const status = el('p', '', message);
    status.setAttribute('role', 'status');
    if (tree.failed || tree.needsTrust) {
      const retry = button('draft-add', '', tree.needsTrust ? tr('Trust…', '信任…') : tr('Retry', '重试'));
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

  function folders(p, more) {
    const unseen = w => !w.refs && !w.reading && w.identity && !w.unregistered && p.data.main;
    return p.data.worktrees.filter(unseen).map(w => {
      const label = tr('Load bookmarks', '加载书签') + ` · ${baseName(w.path)}`;
      return { cls: 'hg-load-marks', title: w.path, match: `${label} ${w.path}`, label,
        run: guard(async () => {
          if (!current(p)) return;
          const content = [...more.childNodes];
          more.disabled = true;
          more.textContent = tr('Loading…', '加载中…');
          await read(p, w);
          if (!current(p) || !more.isConnected) return;
          more.disabled = false;
          more.replaceChildren(...content);
          draw(p, 'target');
          if (w.failed) return toast(w.failed);
          if (!view.menuFrom && !dialog.open) p.bottom.querySelector('.draft-more').click();
        }) };
    });
  }

  async function ready(p, tree) {
    if (!tree.refs && !tree.failed) await read(p, tree);
    if (!current(p) || p.tree !== tree) return;
    if (tree.failed) throw new Error(tree.failed);
    // A quick switch can finish before the initial checkout supplies the project default.
    if (p.target === undefined) {
      await p.root.reading;
      if (!current(p) || p.tree !== tree) return;
      if (p.target === undefined) throw new Error(tr('Choose a mainline or “No mainline”.', '请选择主线或「无主线」。'));
    }
    if (p.target && !p.hgTargets.has(p.target)) {
      const source = p.savedSource;
      if (source) await read(p, source);
      if (!p.hgTargets.has(p.target)) throw new Error(tr('Select the mainline again.', '请重新选择主线。'));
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
    const add = (kind, name, node) => {
      const { path, identity } = loaded;
      const mark = kind === 'bookmark';
      const label = mark && loaded !== p.mainTree ? `${name} · ${baseName(path)}` : name;
      const id = key(kind, name, mark ? path : '');
      if (!refs.has(id)) p.names.push(id);
      refs.set(id, { label, ref: { kind, name, node, path, identity } });
    };
    if (loaded === p.mainTree || (loaded === p.root && !p.mainTree.refs)) {
      for (const b of p.branches) if (!b.closed) add('branch', b.branch, b.node);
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
      field(tr('Bookmark name', '书签名'), name);
      form.append(el('p', '', tr('Activate on first send without creating a branch.',
        '首发时创建并激活书签，不新建命名分支。')));
      const error = el('p', 'wb-error'), actions = el('div', 'row');
      const cancel = button('btn', '', tr('Cancel', '取消'));
      cancel.onclick = () => done(null);
      actions.append(cancel, el('button', 'btn ink', tr('Choose', '确定')));
      form.append(error, actions);
      form.onsubmit = event => {
        event.preventDefault();
        const newBookmark = name.value.trim();
        if (!newBookmark) return;
        if (tree.refs.branches.some(b => b.branch === newBookmark) ||
            tree.refs.bookmarks.some(b => b.bookmark === newBookmark)) {
          error.textContent = tr('Name already in use.', '名称已被使用，请更换。');
          return;
        }
        select(p, tree, { action: 'bookmark', newBookmark, node: tree.node });
        done(null);
      };
      box.append(form);
      setTimeout(() => name.select());
    });
  }
  return { targets, branchKey, add, title, load, read, controls, folders, ready };
};
