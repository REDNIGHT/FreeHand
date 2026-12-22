window.freehandCheckoutSuffix = (prefix, names, ref, refs) => {
  let next = 1;
  for (const [head, choices] of [[prefix, names], [ref, refs]]) {
    for (const name of choices) {
      if (!name.startsWith(head + '-')) continue;
      const n = name.slice(head.length + 1);
      if (/^\d+$/.test(n) && Number.isSafeInteger(+n)) next = Math.max(next, +n + 1);
    }
  }
  return String(next).padStart(2, '0');
};

// Only the new-worktree button on an unsent child asks for a parent checkout.
window.freehandChildCheckout = ({ tr, button, p, tree, source, names, stem, namedBranch, parentBranch }) => {
  const hg = p.hg;
  const prefix = stem.replace(/[^\p{L}\p{N}_.-]+/gu, '-');
  const ref = !source.branch || ['main', 'master', 'default', 'local-dev'].includes(source.branch)
    ? prefix : source.branch;
  const refs = hg ? [...(p.branches || []).map(b => b.branch), ...(tree.refs?.bookmarks || []).map(b => b.bookmark)]
    : p.names;
  const suffix = window.freehandCheckoutSuffix(prefix, names, ref, refs);
  const base = p.explicitTree ? tree : source;
  const parentSource = base === source ? source : undefined;
  if (hg) {
    const here = parentSource ? { ...source, branch: namedBranch, parent_branch: parentBranch,
      bookmark: source.branch !== namedBranch ? source.branch : '' } : tree;
    return window.freehandHgShareForm({ tr, button, source: here, prefix, ref, suffix, child: true, parentSource });
  }
  return openDialog((box, done) => {
    const form = el('form', 'hg-share-form child-checkout');
    const dir = el('input'), branch = el('input');
    const field = (label, control) => {
      const wrap = el('label', '', label);
      wrap.append(control);
      form.append(wrap);
      return wrap;
    };
    dir.type = branch.type = 'text';
    dir.name = 'directory'; branch.name = 'branch';
    dir.required = branch.required = true;
    dir.maxLength = 100; branch.maxLength = 200;
    dir.value = `${prefix}-${suffix}`;
    branch.value = `${ref}-${suffix}`;
    let linked = true;
    branch.oninput = () => { linked = false; };
    dir.oninput = () => {
      if (linked) branch.value = dir.value.startsWith(prefix + '-') ? ref + dir.value.slice(prefix.length) : dir.value;
    };
    form.append(el('h2', '', tr('New worktree', '新建工作树')));
    const from = base.bookmark || base.branch || 'HEAD';
    const start = `${baseName(base.path)} · ${from} · ${base.node.slice(0, 12)}`;
    form.append(el('p', 'raw', `${tr('Start from', '起点')} · ${start}`));
    field(tr('Working directory name', '工作目录名称'), dir);
    field(tr('Branch name', '分支名称'), branch);
    const cancel = button('btn', '', tr('Cancel', '取消')), row = el('div', 'row');
    cancel.onclick = () => done(null);
    row.append(cancel, el('button', 'btn ink', tr('Choose', '确定')));
    form.append(el('p', '', tr('Created on first send. Only committed changes are included.',
      '首次发送时创建，仅继承已提交的内容。')), row);
    form.onsubmit = event => {
      event.preventDefault();
      const directory = dir.value.trim(), name = branch.value.trim();
      if (directory && name) done({ action: 'new', directory, branch: name, base: base.node, parentSource });
    };
    box.append(form);
    setTimeout(() => { dir.focus(); dir.setSelectionRange(dir.value.length - suffix.length, dir.value.length); });
  });
};
