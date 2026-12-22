// A named branch and an optional active bookmark describe one Hg checkout, not two competing locations.
window.freehandHgDraft = ({ tr, button, select, suggestBranch, current, get, draw, trustShare, ask }) => {
  const key = (kind, name, path = '') => JSON.stringify([kind, name, path]);
  const title = mark => mark ? tr('New bookmark', '新建书签') : tr('New named branch', '新建命名分支');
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

  function placeholder(p) {
    const { tree, right } = p;
    right.list.style.setProperty('--rows', 3);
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
    right.list.replaceChildren(status);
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

  function location({ tree, plan }) {
    const { action, branch, mode } = plan;
    if (action === 'update') {
      return { branch: plan.workingBranch, bookmark: plan.isBookmark ? branch : '' };
    }
    if (action === 'create') {
      return { branch: plan.newBranch || plan.workingBranch, bookmark: plan.newBookmark };
    }
    if (action === 'share') {
      const start = plan.workingBranch || (plan.base === tree.node ? tree.branch : plan.base);
      return { branch: mode === 'branch' ? branch : start, bookmark: mode === 'bookmark' ? branch : plan.alsoBookmark };
    }
    return { branch: tree.branch, bookmark: action === 'use' ? tree.bookmark : '' };
  }

  function deselect(p) {
    const { tree, plan } = p;
    if (plan.action === 'share') {
      const mode = plan.mode === 'branch' ? 'branch' : 'folder';
      select(p, tree, { ...plan, mode, branch: mode === 'branch' ? plan.branch : '', alsoBookmark: '' });
    } else if (plan.newBranch) select(p, tree, { ...plan, newBookmark: '' });
    else select(p, tree, { action: tree.bookmark ? 'deactivate' : 'use' });
  }

  function rows(p, chosen) {
    const { tree, plan } = p, rows = [];
    const add = (kind, name, row, pending = false) => {
      const mark = kind === 'bookmark';
      const active = !pending && name === tree[kind];
      const selected = name === chosen[kind];
      const targetKey = key(kind, name, mark ? tree.path : '');
      const tags = () => [pending && tr('New', '待新建'), active && tr('Current', '当前'),
        targetKey === p.target && tr('Mainline', '主线'), row?.closed && tr('Closed', '已关闭')]
        .filter(Boolean).join(' · ');
      rows.push({ name, key: `${kind}:${name}`, targetKey, title: name, match: name, selected, tags,
        glyph: mark ? 'bookmark' : 'gitbranch', disabled: row?.closed && !active,
        select: async () => {
          if (selected) return mark && deselect(p);
          if (active) return select(p, tree);
          if (await ask(p, confirmDialog, tr('Switch on first send?', '首发时切换？'),
              `${tree.path} → ${name}`, tr('Choose', '选择'))) {
            select(p, tree, { action: 'update', branch: name, head: row.node, isBookmark: mark,
              workingBranch: row.branch });
          }
        } });
    };
    const branches = tree.refs?.branches || [];
    if (plan.newBranch || plan.mode === 'branch') add('branch', chosen.branch, null, true);
    if (tree.branch && !branches.some(b => b.branch === tree.branch)) add('branch', tree.branch);
    for (const b of branches) add('branch', b.branch, b);
    const none = tr('No bookmark', '不使用书签');
    rows.push({ title: none, name: none, key: 'none', match: none, selected: !chosen.bookmark,
      disabled: !tree.refs, select: () => chosen.bookmark && deselect(p) });
    if (plan.newBookmark || plan.mode === 'bookmark' || plan.alsoBookmark) add('bookmark', chosen.bookmark, null, true);
    if (plan.action !== 'share') for (const b of tree.refs?.bookmarks || []) add('bookmark', b.bookmark, b);
    return rows;
  }

  function add(p, mark) {
    const { tree, plan } = p;
    const share = plan.action === 'share';
    const starts = [];
    for (const b of tree.refs.branches) if (!b.closed) starts.push({ ...b, kind: 'branch', name: b.branch });
    for (const b of tree.refs.bookmarks) starts.push({ ...b, kind: 'bookmark', name: b.bookmark });
    return openDialog((box, done) => {
      const form = el('form', 'hg-share-form hg-draft-form');
      const field = (label, input) => {
        const wrap = el('label', '', label);
        wrap.append(input);
        form.append(wrap);
        return wrap;
      };
      const name = el('input'), base = el('select'), both = el('input'), extra = el('input');
      name.type = extra.type = 'text';
      name.maxLength = extra.maxLength = 80;
      name.name = 'name'; extra.name = 'bookmark';
      name.value = suggestBranch();
      name.required = true;
      both.type = 'checkbox';
      form.append(el('h2', '', title(mark)), el('p', 'raw', share ? tr('New Hg Share', '新建 Hg Share') : tree.path));
      field(mark ? tr('Bookmark name', '书签名') : tr('Branch name', '分支名'), name);
      base.add(new Option(`${tree.branch} · ${tr('Current revision', '当前提交')}`, ''));
      for (const [i, b] of starts.entries()) {
        const label = b.kind === 'branch' ? tr('Branch', '分支') : tr('Bookmark', '书签');
        base.add(new Option(`${label} · ${b.name}`, String(i)));
        const same = b.kind === plan.start?.kind && b.name === plan.start.name && b.node === plan.start.node;
        if (same || (b.node === plan.head && b.name === plan.branch && (b.kind === 'bookmark') === plan.isBookmark)) {
          base.value = String(i);
        }
      }
      if (share && plan.base !== tree.node) base.add(new Option(plan.base, 'share', true, true));
      field(tr('Start from', '起点'), base);
      if (!mark) {
        field(tr('Also create a bookmark', '同时创建书签'), both).prepend(both);
        const label = field(tr('Bookmark name', '书签名'), extra);
        label.hidden = true;
        both.onchange = () => { label.hidden = !both.checked; extra.required = both.checked; };
      }
      form.append(el('p', '', mark ? tr('Activate on first send without creating a branch.',
        '首发时创建并激活书签，不新建命名分支。') : tr('Set on first send. The first commit records the branch.',
        '首发时设置命名分支，首次提交后写入版本历史。默认不使用书签。')));
      const error = el('p', 'wb-error'), actions = el('div', 'row');
      const cancel = button('btn', '', tr('Cancel', '取消'));
      cancel.onclick = () => done(null);
      actions.append(cancel, el('button', 'btn ink', tr('Choose', '确定')));
      form.append(error, actions);
      form.onsubmit = event => {
        event.preventDefault();
        const value = name.value.trim(), other = both.checked ? extra.value.trim() : '';
        if (!value || (both.checked && !other)) return;
        if (value === other || starts.some(b => (b.kind === 'branch' || !share) && [value, other].includes(b.name))) {
          error.textContent = tr('Name already in use.', '名称已被使用，请更换。');
          return;
        }
        const selected = starts[base.value];
        const workingBranch = selected?.branch || (base.value === 'share' ? plan.workingBranch || plan.base
          : tree.branch);
        const start = selected ? { kind: selected.kind, name: selected.name, node: selected.node }
          : base.value === 'share' ? plan.start : null;
        const newBranch = mark ? plan.newBranch || '' : value;
        const newBookmark = mark ? value : other;
        if (share) {
          const branch = mark && plan.mode === 'branch' ? plan.branch : newBranch;
          select(p, tree, { ...plan, workingBranch, start, mode: branch ? 'branch' : 'bookmark',
            parentSource: base.value === 'share' ? plan.parentSource : undefined,
            branch: branch || newBookmark, alsoBookmark: branch ? newBookmark : '',
            base: start?.node || (base.value === 'share' ? plan.base : tree.node) });
        } else select(p, tree, { action: 'create', newBranch, newBookmark, start, workingBranch });
        done(null);
      };
      box.append(form);
      setTimeout(() => name.select());
    });
  }
  return { targets, location, rows, add, title, load, placeholder, folders, ready };
};
