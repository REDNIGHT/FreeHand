window.freehandWorktreeForm = ({ tr, button, source, create, hg }) => {
  if (hg && source.rev < 0) {
    toast(tr('Make a first commit before creating a Share.'));
    return;
  }
  const prefix = baseName(source.path || source.root).replace(/[^\p{L}\p{N}_.-]+/gu, '-');
  const ref = hg && source.bookmark || prefix;
  let next = 1;
  const names = source.reserved ?? source.worktrees.map(w => baseName(w.path || w.worktree));
  for (const name of names) {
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
    form.append(el('h2', '', hg ? tr('New Hg Share') : tr('New worktree')));
    let base;
    if (hg) {
      base = field('base', tr('Start from a branch, bookmark, revision number or hash'));
      base.placeholder = `${source.branch} · ${source.rev}:${source.node.slice(0, 12)}`;
    } else {
      const from = [baseName(source.path || source.root), source.branch || 'HEAD', source.bookmark,
        source.node?.slice(0, 12)].filter(Boolean);
      form.append(el('p', 'raw', `${tr('Start from')} · ${from.join(' · ')}`));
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
    const dir = field('directory', tr('Working directory name'));
    dir.required = true;
    dir.maxLength = 100;
    dir.value = `${prefix}-${suffix}`;
    const branch = field('branch', hg ? tr('Named branch') : tr('Branch name'));
    branch.maxLength = hg ? 80 : 200;
    branch.required = true;
    const bookmark = hg ? field('bookmark', tr('Bookmark')) : null;
    const noMark = tr('No bookmark');
    const inherited = () => inheritedBranch() || tr('Inherit from starting revision');
    function refresh() {
      error.textContent = '';
      if (branch.readOnly) branch.value = inherited();
      preview.replaceChildren();
      for (const [name, input] of [['worktree', dir], ['gitbranch', branch], ['bookmark', bookmark]]) {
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
        const options = [caption, tr('New')].map((text, i) => {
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
    link(branch, hg ? prefix : ref, inherited, tr('Inherit'));
    if (hg) {
      bookmark.maxLength = 80;
      link(bookmark, ref, () => noMark, tr('None'));
    }
    for (const input of [base, dir, branch, bookmark]) input?.addEventListener('input', refresh);
    refresh();
    const row = el('div', 'row'), cancel = button('btn', '', tr('Cancel'));
    cancel.onclick = () => done(null);
    const submit = el('button', 'btn ink', tr('Create worktree'));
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
        error.textContent = tr('Choose different names for the branch and bookmark.');
        return bookmark.focus();
      }
      const options = { directory: dir.value.trim(), branch: name || mark };
      if (hg) Object.assign(options, { vcs: 'hg', base: base?.value.trim() || source.node,
        mode: name ? 'branch' : mark ? 'bookmark' : 'folder', alsoBookmark: name ? mark : '' });
      submit.disabled = cancel.disabled = true;
      error.textContent = '';
      submit.textContent = tr('Creating…');
      try { await create(options); done(null); }
      catch (err) {
        error.textContent = err.message;
        submit.disabled = cancel.disabled = false;
        submit.textContent = tr('Create worktree');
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
