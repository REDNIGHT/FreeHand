window.freehandWorktreeForm = ({ tr, button, source, create, hg }) => {
  if (hg && source.rev < 0) {
    toast(tr('Make a first commit before creating a Share.', '请先完成首次提交，再新建工作树。'));
    return;
  }
  const prefix = baseName(source.path || source.root).replace(/[^\p{L}\p{N}_.-]+/gu, '-');
  const ref = hg && source.bookmark || prefix;
  let next = 1;
  for (const w of source.worktrees || []) {
    const name = baseName(w.path || w.worktree);
    if (!name.startsWith(prefix + '-')) continue;
    const n = name.slice(prefix.length + 1);
    if (/^\d+$/.test(n) && Number.isSafeInteger(+n)) next = Math.max(next, +n + 1);
  }
  const suffix = String(next).padStart(2, '0');
  return openDialog((box, done) => {
    const form = el('form', 'worktree-form' + (hg ? ' hg-share-form' : ''));
    const error = el('p', 'wb-error'), preview = el('div', 'checkout-preview');
    const field = (name, label) => {
      const wrap = el('div', 'checkout-field'), caption = el('label', '', label), input = el('input');
      input.type = 'text'; input.name = name; input.id = `share-${name}`;
      input.autocomplete = 'off'; input.spellcheck = false;
      caption.htmlFor = input.id;
      wrap.append(caption, input);
      form.append(wrap);
      return input;
    };
    form.append(el('h2', '', hg ? tr('New Hg Share', '新建 Hg Share') : tr('New worktree', '新建工作树')));
    let base;
    if (hg) {
      base = field('base', tr('Start from a branch, bookmark, revision number or hash', '起点：命名分支、书签、修订号或哈希'));
      base.placeholder = `${source.branch} · ${source.rev}:${source.node.slice(0, 12)}`;
    } else {
      const from = [baseName(source.path || source.root), source.branch || 'HEAD', source.bookmark,
        source.node?.slice(0, 12)].filter(Boolean);
      form.append(el('p', 'raw', `${tr('Start from', '起点')} · ${from.join(' · ')}`));
    }
    function inheritedBranch() {
      const start = base?.value.trim();
      if (!start || start === '.' || start === source.node) {
        return source.parent_branch || (!source.new_branch && source.branch);
      }
      const refs = source.refs;
      return refs?.bookmarks?.find(b => b.bookmark === start)?.branch
        || refs?.branches?.find(b => !b.closed && b.branch === start)?.branch;
    }
    const dir = field('directory', tr('Working directory name', '工作目录名称'));
    dir.required = true;
    dir.maxLength = 100;
    dir.value = `${prefix}-${suffix}`;
    const branch = field('branch', hg ? tr('Named branch', '命名分支') : tr('Branch name', '分支名称'));
    branch.maxLength = hg ? 80 : 200;
    branch.required = true;
    const bookmark = hg ? field('bookmark', tr('Bookmark', '书签')) : null;
    const noMark = tr('No bookmark', '无书签');
    const inherited = () => inheritedBranch() || tr('Inherit from starting revision', '沿用起点分支');
    function refresh() {
      error.textContent = '';
      if (branch.readOnly) branch.value = inherited();
      preview.replaceChildren();
      for (const [name, input] of [['folder', dir], ['gitbranch', branch], ['bookmark', bookmark]]) {
        if (!input) continue;
        const value = input.value.trim() || '—';
        const item = el('span');
        item.title = input.title = value;
        item.append(icon(name), el('bdi', 'raw', value));
        preview.append(item);
      }
    }
    function link(input, head, fallback, caption) {
      let custom;
      const suggest = () => {
        const tail = dir.value.startsWith(prefix + '-') ? dir.value.slice(prefix.length + 1) : null;
        const value = tail === null ? dir.value : `${head}-${tail}`;
        return input === bookmark && value === dir.value ? `bookmark/${value}` : value;
      };
      const sync = () => { input.value = input.readOnly ? fallback() : custom ?? suggest(); };
      dir.addEventListener('input', sync);
      input.oninput = () => { custom = input.value; };
      if (hg) {
        const group = el('div', 'ref-modes'), label = input.previousSibling;
        group.setAttribute('role', 'group');
        group.setAttribute('aria-label', label.textContent);
        const options = [caption, tr('New', '新建')].map((text, i) => {
          const b = button('', '', text);
          b.name = `${i ? 'with' : 'without'}-${input.name}`;
          b.setAttribute('aria-controls', input.id);
          b.onclick = () => {
            if (input.required === !!i) return;
            input.required = !!i;
            input.readOnly = !i;
            options.forEach(item => item.setAttribute('aria-pressed', String(item === b)));
            sync();
            refresh();
            if (i) { input.focus(); input.select(); }
          };
          group.append(b);
          return b;
        });
        label.after(group);
        input.required = false;
        input.readOnly = true;
        options.forEach((b, i) => b.setAttribute('aria-pressed', String(!i)));
      }
      sync();
    }
    link(branch, hg ? prefix : ref, inherited, tr('Inherit', '沿用'));
    if (hg) {
      bookmark.maxLength = 80;
      link(bookmark, ref, () => noMark, tr('None', '不使用'));
    }
    for (const input of [base, dir, branch, bookmark]) input?.addEventListener('input', refresh);
    refresh();
    const row = el('div', 'row'), cancel = button('btn', '', tr('Cancel', '取消'));
    cancel.onclick = () => done(null);
    const submit = el('button', 'btn ink', tr('Create worktree', '创建工作树'));
    error.setAttribute('role', 'alert');
    row.append(cancel, submit);
    form.append(preview, error, row);
    form.onsubmit = async event => {
      event.preventDefault();
      if (submit.disabled) return;
      for (const input of [dir, branch, bookmark]) {
        if (input?.required && !input.value.trim()) return input.focus();
      }
      const name = branch.readOnly ? '' : branch.value.trim();
      const mark = bookmark && !bookmark.readOnly ? bookmark.value.trim() : '';
      if (name && name === mark) {
        error.textContent = tr('Choose different names for the branch and bookmark.', '分支和书签不能同名。');
        return bookmark.focus();
      }
      const options = { directory: dir.value.trim(), branch: name || mark };
      if (hg) Object.assign(options, { vcs: 'hg', base: base?.value.trim() || source.node,
        mode: name ? 'branch' : mark ? 'bookmark' : 'folder', alsoBookmark: name ? mark : '' });
      submit.disabled = cancel.disabled = true;
      error.textContent = '';
      submit.textContent = tr('Creating…', '创建中…');
      try { await create(options); done(null); }
      catch (err) {
        error.textContent = err.message;
        submit.disabled = cancel.disabled = false;
        submit.textContent = tr('Create worktree', '创建工作树');
      }
    };
    box.append(form);
    setTimeout(() => {
      if (!dir.isConnected) return;
      dir.focus();
      dir.setSelectionRange(dir.value.length - suffix.length, dir.value.length);
    });
  });
};
