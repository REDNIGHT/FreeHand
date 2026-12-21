// A named branch and an optional active bookmark describe one Hg checkout, not two competing locations.
window.freehandHgDraft = ({ tr, button, select, suggestBranch }) => {
  const key = (kind, name, path = '') => JSON.stringify([kind, name, path]);
  const title = mark => mark ? tr('New bookmark', '新建书签') : tr('New named branch', '新建命名分支');
  function targets(p) {
    const main = p.data.worktrees.find(w => w.main && !w.unregistered && w.refs) || p.root;
    const refs = new Map();
    const add = (tree, kind, name, node) => {
      const { path, identity } = tree;
      const mark = kind === 'bookmark';
      const label = mark && tree !== main ? `${name} · ${baseName(path)}` : name;
      refs.set(key(kind, name, mark ? path : ''), { label, ref: { kind, name, node, path, identity } });
    };
    for (const b of main.refs.branches) if (!b.closed) add(main, 'branch', b.branch, b.node);
    for (const w of p.data.worktrees) {
      if (!w.refs || (w !== p.root && (w.unregistered || !p.data.main))) continue;
      for (const b of w.refs.bookmarks) add(w, 'bookmark', b.bookmark, b.node);
    }
    p.main = key('branch', main.branch);
    p.names = [...refs.keys()];
    p.hgTargets = refs;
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
    const target = p.hgTargets.get(p.target)?.ref;
    const add = (kind, name, row, pending = false) => {
      const mark = kind === 'bookmark';
      const active = !pending && name === tree[kind];
      const selected = name === chosen[kind];
      const main = target?.kind === kind && name === target.name && (!mark || tree.path === target.path);
      const tags = [pending && tr('New', '待新建'), active && tr('Current', '当前'),
        main && tr('Mainline', '主线'), row?.closed && tr('Closed', '已关闭')].filter(Boolean).join(' · ');
      rows.push({ name, key: `${kind}:${name}`, title: name, match: name, selected, tags,
        glyph: mark ? 'bookmark' : 'gitbranch', disabled: row?.closed && !active,
        select: async () => {
          if (selected) return mark && deselect(p);
          if (active) return select(p, tree);
          if (await confirmDialog(tr('Switch on first send?', '首发时切换？'), `${tree.path} → ${name}`,
              tr('Choose', '选择'))) {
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
          select(p, tree, { action: 'share', workingBranch, start, mode: branch ? 'branch' : 'bookmark',
            branch: branch || newBookmark, alsoBookmark: branch ? newBookmark : '',
            base: start?.node || (base.value === 'share' ? plan.base : tree.node) });
        } else select(p, tree, { action: 'create', newBranch, newBookmark, start, workingBranch });
        done(null);
      };
      box.append(form);
      setTimeout(() => name.select());
    });
  }
  return { targets, location, rows, add, title };
};
