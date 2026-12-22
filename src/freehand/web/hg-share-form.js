// Draft and workbench creation share the same choices, but only the workbench writes immediately.
window.freehandHgShareForm = ({ tr, button, source, create, prefix, ref, suffix, parentSource, child = false }) => {
  if (source.rev < 0) {
    toast(tr('Make a first commit before creating a Share.', '请先完成首次提交，再新建工作树。'));
    return;
  }
  return openDialog((box, done) => {
    const form = el('form', 'hg-share-form share-options'), error = el('p', 'wb-error');
    const field = (name, label, optional = false) => {
      const wrap = el('div', 'share-field'), caption = el('label'), input = el('input');
      input.type = 'text'; input.name = name; input.id = `share-${name}`;
      input.autocomplete = 'off'; input.spellcheck = false;
      if (optional) {
        const check = el('input');
        check.type = 'checkbox'; check.name = `with-${name}`;
        input.setAttribute('aria-label', label);
        input.disabled = true;
        input.maxLength = 80;
        check.onchange = () => {
          input.required = check.checked;
          input.disabled = !check.checked;
          error.textContent = '';
        };
        caption.append(check);
      } else caption.htmlFor = input.id;
      caption.append(label);
      wrap.append(caption, input);
      form.append(wrap);
      return input;
    };
    form.append(el('h2', '', tr('New Hg Share', '新建 Hg Share')));
    let base;
    if (child) {
      const from = [baseName(source.path), source.branch, source.bookmark, source.node.slice(0, 12)];
      form.append(el('p', 'raw', `${tr('Start from', '起点')} · ${from.filter(Boolean).join(' · ')}`));
    } else {
      base = field('base', tr('Start from a branch, bookmark, revision number or hash', '起点：命名分支、书签、修订号或哈希'));
      base.placeholder = `${source.branch} · ${source.rev}:${source.node.slice(0, 12)}`;
    }
    const dir = field('directory', tr('Working directory name', '工作目录名称'));
    dir.required = true;
    dir.maxLength = 100;
    dir.value = `${prefix}-${suffix}`;
    const branch = field('branch', tr('New named branch', '新建命名分支'), true);
    const bookmark = field('bookmark', tr('New bookmark', '新建书签'), true);
    function link(input, head) {
      const update = () => {
        const tail = dir.value.startsWith(prefix + '-') ? dir.value.slice(prefix.length + 1) : null;
        const value = tail === null ? dir.value : `${head}-${tail}`;
        input.value = input === bookmark && value === dir.value ? `bookmark/${value}` : value;
      };
      update();
      dir.addEventListener('input', update);
      input.oninput = () => { dir.removeEventListener('input', update); error.textContent = ''; };
    }
    dir.addEventListener('input', () => { error.textContent = ''; });
    link(branch, prefix);
    link(bookmark, ref);
    const row = el('div', 'row'), cancel = button('btn', '', tr('Cancel', '取消'));
    cancel.onclick = () => done(null);
    const submit = el('button', 'btn ink', create ? tr('Create worktree', '创建工作树') : tr('Choose', '确定'));
    error.setAttribute('role', 'alert');
    row.append(cancel, submit);
    form.append(el('p', '', tr('Leave both unchecked to create only a working folder.', '均不勾选时，仅创建工作目录。')));
    if (!create) form.append(el('p', '', tr('Created when the conversation starts.', '首次发送时创建，仅继承已提交的内容。')));
    form.append(error, row);
    form.onsubmit = async event => {
      event.preventDefault();
      if (submit.disabled) return;
      for (const input of [dir, branch, bookmark]) {
        if (!input.disabled && !input.value.trim()) return input.focus();
      }
      const name = branch.disabled ? '' : branch.value.trim();
      const mark = bookmark.disabled ? '' : bookmark.value.trim();
      if (name && name === mark) {
        error.textContent = tr('Choose different names for the branch and bookmark.', '分支和书签不能同名。');
        return bookmark.focus();
      }
      const options = { vcs: 'hg', directory: dir.value.trim(), base: base?.value.trim() || source.node,
        mode: name ? 'branch' : mark ? 'bookmark' : 'folder', branch: name || mark, alsoBookmark: name ? mark : '' };
      if (!create) return done({ ...options, action: 'share', parentSource,
        workingBranch: options.base === source.node ? source.branch : options.base });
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
