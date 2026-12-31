// Initialization belongs to the project, not a conversation. Keep the active draft and model in place.
window.freehandProjectInit = ({ tr, button, current, reload }) => {
  const entry = button('', '');
  entry.id = 'project-init';
  let close;
  function reset() {
    entry.onclick = null;
    entry.remove();
    entry.disabled = false;
    close?.(null);
    close = null;
  }
  function show(page, host = $('composer-tools')) {
    const { tools } = page.init;
    const label = tools.git && tools.hg ? tr('Set up version control')
      : tools.git ? tr('Create Git repository') : tr('Create Hg repository');
    entry.title = label;
    entry.setAttribute('aria-label', label);
    entry.setAttribute('aria-haspopup', 'dialog');
    entry.replaceChildren(host === $('composer-tools') ? '＋' : icon('plus'), el('span', '', label));
    entry.onclick = guard(() => open(page, label));
    host.prepend(entry);
  }
  function open(page, label) {
    if (!current(page) || page.creating || view.sending) return;
    const { identity, tools, trust } = page.init;
    let owner;
    return openDialog((box, done) => {
      close = owner = done;
      const form = el('form', 'init-form');
      const path = el('div', 'trust-folder');
      path.append(icon('folder'), el('bdi', 'raw', page.cwd));
      form.append(el('h2', '', label), path);
      const choices = el('div', 'init-options');
      const names = { git: 'Git', hg: 'Mercurial' };
      let tool = tools.git ? 'git' : 'hg';
      const values = { ...tools };
      for (const id of Object.keys(tools)) {
        const option = el('label'), radio = el('input');
        radio.type = 'radio'; radio.name = 'vcs'; radio.value = id;
        radio.checked = id === tool;
        radio.onchange = () => {
          values[tool] = branch.value;
          tool = id;
          branch.value = values[tool];
          update();
        };
        option.append(radio, names[id]);
        choices.append(option);
      }
      if (choices.childElementCount > 1) form.append(choices);
      const field = (type, name, text) => {
        const wrap = el('label'), input = el('input'), caption = el('span', '', text);
        input.name = name; input.type = type;
        if (type === 'text') {
          input.autocomplete = 'off'; input.spellcheck = false;
          wrap.append(caption, input);
        } else wrap.append(input, caption);
        form.append(wrap);
        return input;
      };
      const branch = field('text', 'branch', '');
      branch.required = true;
      branch.value = values[tool];
      const empty = field('checkbox', 'empty', tr('Create an initial empty commit'));
      const hint = el('p');
      form.append(hint);
      const withMark = field('checkbox', 'withBookmark', tr('Create an initial bookmark'));
      const bookmark = field('text', 'bookmark', tr('Bookmark name'));
      bookmark.maxLength = 80;
      const consent = field('checkbox', 'trust', tr('Trust this project and allow its AGENTS.md and skills to load'));
      consent.parentElement.hidden = trust === true;
      consent.required = trust !== true;
      const error = el('p', 'wb-error');
      error.setAttribute('role', 'alert');
      const actions = el('div', 'row');
      const cancel = button('btn', '', tr('Cancel'));
      cancel.onclick = () => done(null);
      const submit = el('button', 'btn ink', tr('Create'));
      actions.append(cancel, submit);
      form.append(el('p', '', tr('Local only. No existing files will be added or uploaded.')), error, actions);
      function update() {
        const hg = tool === 'hg';
        branch.previousSibling.textContent = hg ? tr('Initial named branch')
          : tr('Initial branch');
        branch.maxLength = hg ? 80 : 200;
        hint.textContent = hg ? tr('A first commit is required for a Share or bookmark.')
          : tr('A first commit is required for a worktree.');
        withMark.parentElement.hidden = !hg;
        withMark.disabled = !empty.checked;
        if (!empty.checked) withMark.checked = false;
        bookmark.required = hg && withMark.checked;
        bookmark.disabled = bookmark.parentElement.hidden = !bookmark.required;
        error.textContent = '';
      }
      empty.onchange = withMark.onchange = update;
      update();
      form.onsubmit = async event => {
        event.preventDefault();
        if (!current(page) || page.creating || view.sending) return;
        if (!branch.value.trim()) return branch.focus();
        if (bookmark.required && !bookmark.value.trim()) return bookmark.focus();
        const data = { folder: page.cwd, identity, vcs: tool, branch: branch.value.trim(), empty: empty.checked,
          bookmark: bookmark.required ? bookmark.value.trim() : '', trust: consent.checked, confirm: true };
        page.creating = true;
        entry.disabled = true;
        form.inert = true;
        submit.textContent = tr('Creating…');
        error.textContent = '';
        try {
          await api('/api/workbench/project-init', data);
          if (!current(page)) return;
          done(true);
          reload();
        } catch (err) {
          if (!current(page)) return;
          if (dialogResolve === done) error.textContent = err.message;
          else toast(err.message);
        } finally {
          page.creating = false;
          if (current(page)) entry.disabled = false;
          form.inert = false;
          submit.textContent = tr('Create');
        }
      };
      box.append(form);
    }).finally(() => { if (close === owner) close = null; });
  }
  return { show, reset };
};
