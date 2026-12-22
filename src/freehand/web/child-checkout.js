// Only the new-worktree button on an unsent child asks for a parent checkout.
window.freehandChildCheckout = ({ tr, button, p, tree, source, names, stem, namedBranch }) => {
  const hg = p.hg;
  const prefix = stem.replace(/[^\p{L}\p{N}_.-]+/gu, '-');
  const ref = !source.branch || ['main', 'master', 'default', 'local-dev'].includes(source.branch)
    ? prefix : source.branch;
  let next = 1;
  const refs = hg ? [...(p.branches || []).map(b => b.branch), ...(tree.refs?.bookmarks || []).map(b => b.bookmark)]
    : p.names;
  for (const [head, choices] of [[prefix, names], [ref, refs]]) {
    for (const name of choices) {
      if (!name.startsWith(head + '-')) continue;
      const n = name.slice(head.length + 1);
      if (/^\d+$/.test(n) && Number.isSafeInteger(+n)) next = Math.max(next, +n + 1);
    }
  }
  const suffix = String(next).padStart(2, '0');
  return openDialog((box, done) => {
    const form = el('form', 'hg-share-form child-checkout');
    const dir = el('input'), branch = el('input'), mode = el('select');
    const field = (label, control) => {
      const wrap = el('label', '', label);
      wrap.append(control);
      form.append(wrap);
      return wrap;
    };
    dir.type = branch.type = 'text';
    dir.name = 'directory'; branch.name = 'branch';
    dir.required = branch.required = true;
    dir.maxLength = 100; branch.maxLength = hg ? 80 : 200;
    dir.value = `${prefix}-${suffix}`;
    branch.value = `${ref}-${suffix}`;
    let linked = true;
    branch.oninput = () => { linked = false; };
    dir.oninput = () => {
      if (linked) branch.value = dir.value.startsWith(prefix + '-') ? ref + dir.value.slice(prefix.length) : dir.value;
    };
    form.append(el('h2', '', hg ? tr('New Hg Share', '新建 Hg Share') : tr('New worktree', '新建工作树')));
    const base = p.explicitTree ? tree : source;
    const from = base.bookmark || base.branch || 'HEAD';
    const start = `${baseName(base.path)} · ${from} · ${base.node.slice(0, 12)}`;
    form.append(el('p', 'raw', `${tr('Start from', '起点')} · ${start}`));
    field(tr('Working directory name', '工作目录名称'), dir);
    if (hg) {
      mode.add(new Option(tr('Working folder only', '仅工作目录'), 'folder'));
      mode.add(new Option(tr('Independent bookmark', '独立书签'), 'bookmark'));
      mode.add(new Option(tr('New named branch', '新建命名分支'), 'branch'));
      field(tr('Mode', '创建方式'), mode);
    }
    const label = field(tr('Branch name', '分支名称'), branch);
    if (hg) {
      mode.onchange = () => {
        label.hidden = branch.disabled = mode.value === 'folder';
        label.firstChild.textContent = mode.value === 'bookmark'
          ? tr('Bookmark name', '书签名称') : tr('Branch name', '分支名称');
      };
      mode.onchange();
    }
    const cancel = button('btn', '', tr('Cancel', '取消')), row = el('div', 'row');
    cancel.onclick = () => done(null);
    row.append(cancel, el('button', 'btn ink', tr('Choose', '确定')));
    form.append(el('p', '', tr('Created on first send. Only committed changes are included.',
      '首次发送时创建，仅继承已提交的内容。')), row);
    form.onsubmit = event => {
      event.preventDefault();
      const directory = dir.value.trim(), name = branch.disabled ? '' : branch.value.trim();
      if (!directory || (!branch.disabled && !name)) return;
      done({ action: hg ? 'share' : 'new', directory, branch: name, base: base.node,
        parentSource: base === source ? source : undefined, mode: hg ? mode.value : undefined,
        workingBranch: base === source ? namedBranch : base.branch });
    };
    box.append(form);
    setTimeout(() => { dir.focus(); dir.setSelectionRange(dir.value.length - suffix.length, dir.value.length); });
  });
};
